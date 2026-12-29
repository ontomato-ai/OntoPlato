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
import { withIdentityDraftDecision } from './modelingIdentityDecision.js'
import { t } from '@/i18n'


function sendIdentityEdit(config) {
  return withIdentityDraftDecision(config, request, async feedback => {
    const { Modal } = await import('ant-design-vue')
    return new Promise(resolve => Modal.confirm({ title: feedback.message,
      content: feedback.issues.map(i => i.reason).join('；'), okText: t('仅保存草稿'), cancelText: t('返回修改'),
      onOk: () => resolve(true), onCancel: () => resolve(false) }))
  })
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

  // 当前用户自助维护资料（目前仅姓名）；邮箱/部门由 SSO 与管理员维护
  updateProfile: (data) => request({ url: '/v1/auth/me', method: 'PUT', data }),

  // 密保问题（2026-10-19：无邮件/短信能力下的自助找回密码）
  getSecurityQuestions: () => request({ url: '/v1/auth/security-questions', method: 'GET' }),
  updateSecurityQuestions: (data) => request({ url: '/v1/auth/security-questions', method: 'PUT', data }),
  startSecurityQuestionReset: (account) => request({
    url: '/v1/auth/password-reset/security-question/start',
    method: 'POST',
    data: { account },
    silentError: true,
    silentBusinessError: true
  }),
  confirmSecurityQuestionReset: (data) => request({
    url: '/v1/auth/password-reset/security-question/confirm',
    method: 'POST',
    data,
    silentError: true,
    silentBusinessError: true
  }),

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
  },

  // 2026-10-19：部署环境没有邮件/短信能力，前端不再提供邮件重置入口；
  // 「忘记密码」统一走密保问题（auth.startSecurityQuestionReset / confirmSecurityQuestionReset）。
  // 后端 /password-reset/request|confirm 仍保留（管理员/未来接入邮件时可复用），但 UI 不再调用。

  previewTrainingInvitation: (token) => request({
    url: `/v1/auth/training-invitations/${encodeURIComponent(token)}/preview`,
    method: 'GET',
    silentError: true
  }),

  registerByTrainingInvitation: (data) => request({
    url: '/v1/auth/training-invitations/register',
    method: 'POST',
    data
  })
}

// ========== Projects API ==========
export const projects = {
  list: (params) => request({ url: '/v1/projects', method: 'GET', params }),

  get: (projectId, options = {}) => request({ ...options, url: `/v1/projects/${projectId}`, method: 'GET' }),

  /**
   * 登录后项目落点：由后端按「该用户最近打开的项目」决策（服务端记忆，不依赖浏览器缓存）。
   * 返回 { mode: 'project' | 'start', project_id }。
   */
  getEntry: () => request({ url: '/v1/projects/entry', method: 'GET', silentError: true }),

  /** 记录「该用户最近打开的项目」（进入项目工作台时上报；失败静默，不能阻塞页面）。 */
  visit: (projectId) => request({
    url: `/v1/projects/${projectId}/visit`,
    method: 'POST',
    silentError: true,
  }),

  getCompatibility: (projectId) => request({
    url: `/v1/projects/${projectId}/compatibility`,
    method: 'GET',
    projectId,
    noCache: true,
    silentError: true,
    skipAuthErrorHandling: true,
  }),

  retryCompatibility: (projectId) => request({
    url: `/v1/projects/${projectId}/compatibility/retry`,
    method: 'POST',
    projectId,
    silentError: true,
    skipAuthErrorHandling: true,
  }),

  listResources: (projectId, params = {}) => request({
    url: `/v1/projects/${projectId}/resources`,
    method: 'GET',
    params,
    silentError: true,
  }),

  /**
   * 左栏菜单统计（用户 2026-10-19）：一次请求返回资料库/数据来源/知识资产/问数语义四个数字。
   * 口径由后端统一（知识资产走 COUNT，不再拉完整知识目录）；`fresh: true` 绕过服务端短 TTL 缓存，
   * 用于用户上传/AI 完成后的及时刷新。前端失败静默（徽章保留旧值，不弹 toast）。
   */
  getMenuCounts: (projectId, params = {}) => request({
    url: `/v1/projects/${projectId}/menu-counts`,
    method: 'GET',
    params: { fresh: params.fresh === true ? true : undefined },
    silentError: true,
  }),

  create: (data) => request({ url: '/v1/projects', method: 'POST', data }),

  update: (projectId, data) => request({ url: `/v1/projects/${projectId}`, method: 'PUT', data }),

  toggleFavorite: (projectId, isFavorite) => request({ url: `/v1/projects/${projectId}/favorite`, method: 'PUT', data: { is_favorite: isFavorite } }),

  delete: (projectId) => request({ url: `/v1/projects/${projectId}`, method: 'DELETE' }),

  getMembers: (projectId) => request({ url: `/v1/projects/${projectId}/members`, method: 'GET' }),

  listMemberCandidates: (projectId, params = {}) => request({
    url: `/v1/projects/${projectId}/member-candidates`,
    method: 'GET',
    params,
  }),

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

  getSourceChangePolicy: (projectId) => request({
    url: `/v1/projects/${projectId}/source-change-policy`,
    method: 'GET',
  }),

  saveSourceChangePolicy: (projectId, data) => request({
    url: `/v1/projects/${projectId}/source-change-policy`,
    method: 'PUT',
    data,
  }),

  getSyncExecutionPolicy: (projectId) => request({
    url: `/v1/projects/${projectId}/sync-execution-policy`,
    method: 'GET',
  }),

  saveSyncExecutionPolicy: (projectId, data) => request({
    url: `/v1/projects/${projectId}/sync-execution-policy`,
    method: 'PUT',
    data,
  }),

  runSyncNow: (projectId) => request({
    url: `/v1/projects/${projectId}/sync-now`,
    method: 'POST',
  }),
  
  getSettingsSnapshot: (projectId) => request({ url: `/v1/projects/${projectId}/settings/snapshot`, method: 'GET' }),

  getDomainTags: (projectId) => request({ url: `/v1/projects/${projectId}/domain-tags`, method: 'GET' }),

  listSettingAudits: (projectId, params) => request({ url: `/v1/projects/${projectId}/setting-audits`, method: 'GET', params })
}

// ========== Platform Overview API ==========
export const platform = {
  getOverview: (params) => request({ url: '/v1/platform/overview', method: 'GET', params }),

  // API Client（平台消费方）清单：本体管理器“应用绑定”用 tenant_id 匹配消费方。
  listClients: (params = {}) => request({
    url: '/v1/platform/clients',
    method: 'GET',
    params,
    silentError: true,
  }),

  // 本体管理器集成密钥（读写/只读），主服务签发、复制、吊销。
  listOntologyIntegrations: () => request({ url: '/v1/platform/ontology-integrations', method: 'GET' }),
  createOntologyIntegration: (data) => request({ url: '/v1/platform/ontology-integrations', method: 'POST', data }),
  issueOntologyIntegrationKey: (clientId, data = {}) => request({
    url: `/v1/platform/ontology-integrations/${clientId}/keys`,
    method: 'POST',
    data,
  }),
  revokeOntologyIntegrationKey: (clientId, keyId) => request({
    url: `/v1/platform/ontology-integrations/${clientId}/keys/${encodeURIComponent(keyId)}`,
    method: 'DELETE',
  }),
  revokeOntologyIntegration: (clientId) => request({
    url: `/v1/platform/ontology-integrations/${clientId}`,
    method: 'DELETE',
  }),
}

// ========== Namespace API ==========
export const namespaces = {
  list: (projectId) => request({ url: `/v1/projects/${projectId}/namespaces`, method: 'GET' }),
}

// ========== 透传工作台 API 已随透传模式下线删除（2026-10-10）==========
// 数据库直连 JSONRule 改由 data-sync 的 relational-jsonrule 端点从标准本体生成，不再经主后端产物接口。

// ========== Data Access API ==========
export const dataAccess = {
  // 连接器
  listConnectors: projectId => request({
    url: '/v1/data-access/connectors',
    method: 'GET',
    params: projectId ? { project_id: projectId } : undefined,
  }),
  listApiProviderDefinitions: (projectId, params = {}) => request({
    url: '/v1/data-access/api-provider-definitions',
    method: 'GET',
    params: { project_id: projectId, ...params },
  }),
  createApiProviderDefinition: data => request({
    url: '/v1/data-access/api-provider-definitions',
    method: 'POST',
    data,
  }),
  updateApiProviderDefinition: (definitionId, data) => request({
    url: `/v1/data-access/api-provider-definitions/${definitionId}`,
    method: 'PUT',
    data,
  }),
  disableApiProviderDefinition: (definitionId, projectId) => request({
    url: `/v1/data-access/api-provider-definitions/${definitionId}`,
    method: 'DELETE',
    params: { project_id: projectId },
  }),
  createApiSourceOnboardingDraft: data => request({
    url: '/v1/data-access/api-source-onboarding/drafts', method: 'POST', data,
  }),
  listApiSourceOnboardingDrafts: projectId => request({
    url: '/v1/data-access/api-source-onboarding/drafts', method: 'GET', params: { project_id: projectId },
  }),
  getApiSourceOnboardingDraft: (draftId, projectId) => request({
    url: `/v1/data-access/api-source-onboarding/drafts/${draftId}`, method: 'GET', params: { project_id: projectId },
  }),
  updateApiSourceOnboardingDraft: (draftId, data) => request({
    url: `/v1/data-access/api-source-onboarding/drafts/${draftId}`, method: 'PATCH', data,
  }),
  saveApiSourceOnboardingCredentials: (draftId, data) => request({
    url: `/v1/data-access/api-source-onboarding/drafts/${draftId}/credentials`, method: 'POST', data,
  }),
  probeApiSourceOnboardingDraft: (draftId, data) => request({
    url: `/v1/data-access/api-source-onboarding/drafts/${draftId}/probe`, method: 'POST', data,
  }),
  commitApiSourceOnboardingDraft: (draftId, data) => request({
    url: `/v1/data-access/api-source-onboarding/drafts/${draftId}/commit`, method: 'POST', data,
  }),
  parseApiContractMaterial: (projectId, content, sourceName = '') => request({
    url: '/v1/data-access/api-source-onboarding/parse-contract',
    method: 'POST',
    params: { project_id: projectId, source_name: sourceName },
    data: content,
    headers: { 'Content-Type': 'text/plain' },
  }),
  parseApiContractFile: (projectId, file) => {
    const fd = new FormData()
    fd.append('file', file)
    return request({
      url: '/v1/data-access/api-source-onboarding/parse-contract-file',
      method: 'POST',
      data: fd,
      params: { project_id: projectId },
    })
  },
  fetchApiContractUrl: data => request({
    url: '/v1/data-access/api-source-onboarding/fetch-contract', method: 'POST', data,
  }),
  startApiSourceOAuth: (draftId, data) => request({
    url: `/v1/data-access/api-source-onboarding/drafts/${draftId}/oauth/start`, method: 'POST', data,
  }),

  testApiSource: data => request({
    url: '/v1/data-access/api-sources/test-connection', method: 'POST', data,
  }),
  discoverApiSourceResources: data => request({
    url: '/v1/data-access/api-sources/discover', method: 'POST', data,
  }),
  fetchApiSourceSchema: data => request({
    url: '/v1/data-access/api-sources/schema', method: 'POST', data,
  }),
  previewApiSource: data => request({
    url: '/v1/data-access/api-sources/preview', method: 'POST', data,
  }),
  createApiSourceBinding: data => request({
    url: '/v1/data-access/api-sources/bindings', method: 'POST', data,
  }),
  listApiSourceBindings: params => request({
    url: '/v1/data-access/api-sources/bindings', method: 'GET', params,
  }),
  certifyApiSourceBinding: (bindingId, data) => request({
    url: `/v1/data-access/api-sources/bindings/${bindingId}/certify`, method: 'POST', data,
  }),
  createApiSourcePolicy: data => request({
    url: '/v1/data-access/api-sources/policies', method: 'POST', data,
  }),
  listApiSourcePolicies: params => request({
    url: '/v1/data-access/api-sources/policies', method: 'GET', params,
  }),
  updateApiSourcePolicy: (policyId, data) => request({
    url: `/v1/data-access/api-sources/policies/${policyId}`, method: 'PATCH', data,
  }),
  runApiSourcePolicyNow: (policyId, projectId) => request({
    url: `/v1/data-access/api-sources/policies/${policyId}/run-now`,
    method: 'POST',
    params: { project_id: projectId },
  }),

  fetchSchemas: (sourceId, projectId) => request({
    url: `/v1/data-access/sources/${sourceId}/tables`,
    method: 'GET',
    params: { project_id: projectId },
  }),

  // 只读 SQL 数据集（逻辑数据集）：把一条受控 SELECT 物化成项目内的可建模来源。
  // 口径与安全边界见后端 services/sql_dataset_service.py（只允许单条 SELECT/WITH、
  // 禁注释与一切写操作/DDL、行数上限由服务强制）。
  listInstanceExtractionVersions: (projectId, datasourceId, tableName) => request({
    url: '/v1/data-access/sql-datasets/extraction-versions',
    method: 'GET',
    params: { project_id: projectId, datasource_id: datasourceId, table_name: tableName },
    silentError: true,
  }),
  inspectJointPreparation: (projectId, data) => request({
    url: '/v1/data-access/sql-datasets/joint-preparations/inspect', method: 'POST',
    params: { project_id: projectId }, data, timeout: 600000,
  }),
  startJointPreparation: (projectId, data) => request({
    url: '/v1/data-access/sql-datasets/joint-preparations', method: 'POST', params: { project_id: projectId }, data,
  }),
  jointPreparationStatus: (projectId, id) => request({
    url: `/v1/data-access/sql-datasets/joint-preparations/${id}`, params: { project_id: projectId },
  }),
  retryJointPreparation: (projectId, id) => request({
    url: `/v1/data-access/sql-datasets/joint-preparations/${id}/retry`, method: 'POST', params: { project_id: projectId },
  }),
  extractionDependencies: (projectId, datasourceId, table, offset = 0, limit = 25) => request({
    url: `/v1/data-access/sql-datasets/${datasourceId}/instance-versions/${encodeURIComponent(table)}/dependencies`,
    params: { project_id: projectId, offset, limit },
  }),
  createSqlDataset: (projectId, data) => request({
    url: '/v1/data-access/sql-datasets',
    method: 'POST',
    params: { project_id: projectId },
    ...(data?.instance_derivation ? { timeout: 600000, silentError: true } : {}),
    data,
  }),
  previewCanvasCompositionDataset: (projectId, data) => request({
    url: '/v1/data-access/canvas-composition-datasets/preview',
    method: 'POST',
    params: { project_id: projectId },
    silentBusinessError: true,
    silentError: true,
    data,
  }),
  createCanvasCompositionDataset: (projectId, data, expectedResult) => request({
    url: '/v1/data-access/canvas-composition-datasets',
    method: 'POST',
    params: { project_id: projectId, expected_result: expectedResult },
    silentBusinessError: true,
    silentError: true,
    data,
  }),
  listSqlDatasets: projectId => request({
    url: '/v1/data-access/sql-datasets',
    method: 'GET',
    params: { project_id: projectId },
  }),
  deleteSqlDataset: (projectId, tableName) => request({
    url: `/v1/data-access/sql-datasets/${encodeURIComponent(tableName)}`,
    method: 'DELETE',
    params: { project_id: projectId },
  }),

  // 在线数据来源确定性结构读取（DDL + 受控采样），不做 AI 结构识别
  recognizeConnectionStructure: (sourceId, projectId) => request({
    url: `/v1/data-access/sources/${sourceId}/recognize-structure`,
    method: 'POST',
    params: { project_id: projectId },
  }),
  // 关系型/在线数据库连接测试（临时配置，不落库）
  testDatabaseConnection: data => request({
    url: '/v1/data-access/sources/test-database-connection',
    method: 'POST',
    data,
  }),
  // 复测已保存数据来源的连接（服务端水合凭据，不回传密码）
  testExistingDatasourceConnection: (sourceId, projectId) => request({
    url: `/v1/data-access/sources/${sourceId}/test-connection`,
    method: 'POST',
    params: { project_id: projectId },
  }),
  // 轮询在线数据来源确定性结构读取进度（新增数据来源后的进度弹框）
  getStructureRecognitionStatus: (sourceId, projectId) => request({
    url: `/v1/data-access/sources/${sourceId}/structure-recognition-status`,
    method: 'GET',
    params: { project_id: projectId },
  }),

  // 项目级关系候选确认（候选来自确定性画像 + verify_relationship_candidates 核验）
  confirmRelationships: (projectId, candidates) => request({
    url: '/v1/data-access/relationships/confirm',
    method: 'POST',
    params: { project_id: projectId },
    data: { candidates },
  }),
  deleteRelationship: (projectId, { source, target }) => request({
    url: '/v1/data-access/relationships',
    method: 'DELETE',
    params: { project_id: projectId },
    data: { source, target },
  }),
  // 编辑平台识别/人工来源的关系事实：改关系说明或重新指向端点
  updateRelationship: (projectId, data = {}) => request({
    url: '/v1/data-access/relationships',
    method: 'PUT',
    params: { project_id: projectId },
    data,
  }),

  // 文件型数据来源：表/字段中文注释维护与表移除（不改动原始文件）
  updateFileTableComment: (sourceId, tableName, data, projectId) => request({
    url: `/v1/data-access/sources/${sourceId}/tables/${encodeURIComponent(tableName)}/comment`,
    method: 'PUT',
    params: { project_id: projectId },
    data,
  }),
  updateFileTableColumn: (sourceId, tableName, columnName, data, projectId) => request({
    url: `/v1/data-access/sources/${sourceId}/tables/${encodeURIComponent(tableName)}/columns/${encodeURIComponent(columnName)}`,
    method: 'PUT',
    params: { project_id: projectId },
    data,
  }),
  // 字段级取值契约：关系连接/对象身份解析时如何从嵌套值（如 API 关联记录）取键
  updateFieldValueBinding: (sourceId, tableName, fieldName, data, projectId) => request({
    url: `/v1/data-access/sources/${sourceId}/tables/${encodeURIComponent(tableName)}/fields/${encodeURIComponent(fieldName)}/value-binding`,
    method: 'PATCH',
    params: { project_id: projectId },
    data,
  }),
  // 修正字段语义类型：按已持久化行的真实值域重算依据，一致才落库
  updateFileTableColumnType: (sourceId, tableName, columnName, data, projectId) => request({
    url: `/v1/data-access/sources/${sourceId}/tables/${encodeURIComponent(tableName)}/columns/${encodeURIComponent(columnName)}/type`,
    method: 'PUT',
    params: { project_id: projectId },
    data,
  }),
  // 批量按值域画像修正字段类型（并可级联本体属性类型；任一列不合格整批不写）
  updateFileTableColumnTypesBatch: (sourceId, data, projectId) => request({
    url: `/v1/data-access/sources/${sourceId}/columns/types`,
    method: 'PUT',
    params: { project_id: projectId },
    data,
  }),

  // 类型就绪摘要（2026-10-11）：逐列给出裁决类型/定稿来源/依据状态/是否需复核，
  // 编辑表信息弹框与数据来源树徽标都读这一份事实，避免两处各算一遍。
  fetchSourceTypeReadiness: (sourceId, projectId, refreshTable) => request({
    url: `/v1/data-access/sources/${sourceId}/type-readiness`,
    method: 'get',
    params: { project_id: projectId, ...(refreshTable ? { refresh_table: refreshTable } : {}) },
  }),

  // 身份就绪摘要（2026-10-11）：文件型数据来源的主键/候选键契约。
  // scan=false 只回传声明主键（轻量，供树徽标）；scan=true 按已落库全量行做唯一性扫描，耗时。
  fetchSourceIdentityReadiness: (sourceId, projectId, options = {}) => request({
    url: `/v1/data-access/sources/${sourceId}/identity-readiness`,
    method: 'get',
    params: { project_id: projectId, scan: options.scan === true },
  }),
  // 采用候选键为主键声明（写审计，可回滚）
  applySourceIdentityCandidate: (sourceId, data, projectId) => request({
    url: `/v1/data-access/sources/${sourceId}/identity-readiness/apply`,
    method: 'post',
    params: { project_id: projectId },
    data,
  }),

  updateFileTablePrimaryKey: (sourceId, tableName, data, projectId) => request({
    url: `/v1/data-access/sources/${sourceId}/tables/${encodeURIComponent(tableName)}/primary-key`,
    method: 'PUT',
    params: { project_id: projectId },
    data,
  }),
  removeFileTable: (sourceId, tableName, projectId, data = {}) => request({
    url: `/v1/data-access/sources/${sourceId}/tables/${encodeURIComponent(tableName)}`,
    method: 'DELETE',
    params: { project_id: projectId },
    data,
  }),
  listExcludedFileTables: (sourceId, projectId) => request({
    url: `/v1/data-access/sources/${sourceId}/excluded-tables`,
    method: 'GET',
    params: { project_id: projectId },
  }),
  restoreExcludedFileTable: (sourceId, name, projectId) => request({
    url: `/v1/data-access/sources/${sourceId}/excluded-tables/${encodeURIComponent(name)}`,
    method: 'DELETE',
    params: { project_id: projectId },
  }),

  getModelingScope: (projectId, params = {}) => request({
    url: '/v1/data-access/modeling-scope',
    method: 'GET',
    projectId,
    params: { project_id: projectId, ...params },
  }),

  previewModelingScopeImpact: (data, projectId) => request({
    url: '/v1/data-access/modeling-scope/impact',
    method: 'POST',
    projectId,
    params: { project_id: projectId },
    data,
  }),

  updateModelingScope: (data, projectId) => request({
    url: '/v1/data-access/modeling-scope',
    method: 'PATCH',
    projectId,
    params: { project_id: projectId },
    data,
  }),

  resolveModelingScopeConflicts: (data, projectId) => request({
    url: '/v1/data-access/modeling-scope/conflicts/resolve',
    method: 'POST',
    projectId,
    params: { project_id: projectId },
    data,
  }),

  resolveModelingScopeStaleRule: (data, projectId) => request({
    url: '/v1/data-access/modeling-scope/stale-rules/resolve',
    method: 'POST',
    projectId,
    params: { project_id: projectId },
    data,
  }),

  previewData: (sourceId, params, { silentError = false, noCache = false } = {}) => request({
    url: `/v1/data-access/sources/${sourceId}/preview`, method: 'GET', params, silentError, noCache,
  }),

  lookupPreviewKeys: (sourceId, projectId, data) => request({
    url: `/v1/data-access/sources/${sourceId}/preview/lookup`,
    method: 'POST',
    params: { project_id: projectId },
    data,
    silentError: true,
  }),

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

  // 数据来源
  listSources: (params, config = {}) => request({ url: '/v1/data-access/sources', method: 'GET', params, ...config }),

  reconcileSourceCatalog: (data, projectId) => request({
    url: '/v1/data-access/sources/catalog/reconciliation',
    method: 'POST',
    data,
    params: { project_id: projectId },
  }),

  getSourceCatalogTaskStatus: (taskId, projectId) => request({
    url: `/v1/data-access/sources/catalog/reconciliation/${encodeURIComponent(taskId)}`,
    method: 'GET',
    params: { project_id: projectId },
  }),

  getSource: (sourceId, projectId) => request({ url: `/v1/data-access/sources/${sourceId}`, method: 'GET', params: { project_id: projectId } }),

  createSource: (data, projectId) => request({ url: '/v1/data-access/sources', method: 'POST', data, params: { project_id: projectId } }),

  uploadSourceFile: (file, projectId, params = {}) => {
    if (file?.size > CHUNKED_UPLOAD_THRESHOLD) {
      return uploadFileInChunks(projectId, file, {
        module: 'data_access',
        entity_type: 'datasource',
        ...params,
      })
    }
    const report = createUploadProgressReporter(params, file)
    report(0)
    const formData = new FormData()
    formData.append('file', file)
    return request({
      url: '/v1/data-access/sources/upload-file',
      method: 'POST',
      data: formData,
      params: { project_id: projectId, ...uploadQueryParams(params) },
      timeout: 120000,
      onUploadProgress: (event) => report(event?.loaded || 0),
    }).then((response) => {
      report(Number(file?.size || 0), { done: true })
      return response
    })
  },

  parseUploadedSourceFile: (data, projectId) => request({
    url: '/v1/data-access/sources/parse-uploaded-file',
    method: 'POST',
    data,
    params: { project_id: projectId },
    timeout: 300000,
    silentError: true,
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

  // 删除前影响面（2026-10-09）：会一并删除/标记的上传原件、字段映射、知识素材、待批准批次。
  getDeletionImpact: (projectId, datasourceIds) => request({
    url: '/v1/data-access/sources/deletion-impact',
    method: 'GET',
    params: { project_id: projectId, datasource_ids: (datasourceIds || []).join(',') },
  }),

  deleteSource: (sourceId, projectId, purgeFiles = true) => request({
    url: `/v1/data-access/sources/${sourceId}`,
    method: 'DELETE',
    params: { project_id: projectId, purge_files: purgeFiles !== false },
  }),

  batchDeleteSources: (projectId, datasourceIds, purgeFiles = true) => request({
    url: '/v1/data-access/sources/batch-delete',
    method: 'POST',
    params: { project_id: projectId },
    data: { datasource_ids: datasourceIds, purge_files: purgeFiles !== false }
  }),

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

  scanSchemaDrift: (projectId, datasourceId, options = {}) => request({
    url: '/v1/data-access/schema-drift/scan',
    method: 'POST',
    params: {
      project_id: projectId,
      ...(datasourceId ? { datasource_id: datasourceId } : {}),
      ...(options.force ? { force: true } : {}),
      ...(options.trigger ? { trigger: options.trigger } : {}),
    },
  }),

  getSourceCDCStatus: (sourceId, projectId) => request({
    url: `/v1/data-access/sources/${sourceId}/cdc`,
    method: 'GET',
    params: { project_id: projectId },
  }),

  createSourceCDCTask: (sourceId, data, projectId) => request({
    url: `/v1/data-access/sources/${sourceId}/cdc`,
    method: 'POST',
    params: { project_id: projectId },
    data,
  }),

  operateSourceCDC: (sourceId, action, projectId) => request({
    url: `/v1/data-access/sources/${sourceId}/cdc/${action}`,
    method: 'POST',
    params: { project_id: projectId },
  }),

  scanDataChange: (sourceId, projectId) => request({
    url: `/v1/data-access/sources/${sourceId}/scan-data-change`,
    method: 'POST',
    params: { project_id: projectId },
  }),

  // 变更管理
  listChanges: (params) => request({ url: '/v1/data-access/changes', method: 'GET', params }),
  getDataSourceChangePolicy: (projectId, sourceId) => request({
    url: '/v1/data-access/source-change-policy',
    method: 'GET',
    params: { project_id: projectId, source_id: sourceId },
  }),
  saveDataSourceChangePolicy: (projectId, sourceId, data) => request({
    url: '/v1/data-access/source-change-policy',
    method: 'PUT',
    params: { project_id: projectId, source_id: sourceId },
    data,
  }),

  getChange: (changeId, projectId) => request({ url: `/v1/data-access/changes/${changeId}`, method: 'GET', params: projectId ? { project_id: projectId } : {} }),

  getChangeRows: (changeId, projectId, params = {}) => request({
    url: `/v1/data-access/changes/${encodeURIComponent(changeId)}/rows`,
    method: 'GET',
    params: projectId ? { project_id: projectId, ...params } : params,
    silentError: true,
  }),

  getSourceChangeRenameCandidates: (changeId, projectId) => request({
    url: `/v1/data-access/changes/${changeId}/rename-candidates`,
    method: 'GET',
    params: { project_id: projectId },
    silentError: true,
  }),

  bindSourceChangeRename: (changeId, projectId, counterpartChangeId, confirmationReason = '') => request({
    url: `/v1/data-access/changes/${changeId}/rename-binding`,
    method: 'POST',
    params: { project_id: projectId },
    silentError: true,
    data: {
      counterpart_change_id: counterpartChangeId,
      confirmation_reason: confirmationReason,
    },
  }),

  previewSourceChangeImpact: (changeId, projectId) => request({ url: `/v1/data-access/changes/${changeId}/impact-preview`, method: 'POST', params: { project_id: projectId } }),

  approveSourceChange: (changeId, projectId, expectedSnapshotId, confirmationReason) => request({
    url: `/v1/data-access/changes/${changeId}/approve`,
    method: 'POST',
    params: {
      project_id: projectId,
      ...(expectedSnapshotId ? { expected_snapshot_id: expectedSnapshotId } : {}),
    },
    data: { confirmation_reason: confirmationReason },
  }),

  applySourceChange: (changeId, projectId, expectedSnapshotId) => request({
    url: `/v1/data-access/changes/${changeId}/apply`,
    method: 'POST',
    params: { project_id: projectId, expected_snapshot_id: expectedSnapshotId },
  }),
  createSourceChangeSync: (changeId, projectId) => request({
    url: `/v1/data-access/changes/${encodeURIComponent(changeId)}/sync`,
    method: 'POST',
    params: { project_id: projectId },
  }),

  rejectSourceChange: (changeId, projectId, reason = '') => request({
    url: `/v1/data-access/changes/${changeId}/reject`,
    method: 'POST',
    params: { project_id: projectId },
    data: reason ? { reason } : undefined,
  }),

  recheckSourceChange: (changeId, projectId) => request({
    url: `/v1/data-access/changes/${changeId}/recheck`,
    method: 'POST',
    params: { project_id: projectId },
  }),

  getSourceRowScope: (datasourceId, projectId) => request({
    url: `/v1/data-access/sources/${datasourceId}/row-scope`,
    method: 'GET',
    params: { project_id: projectId },
  }),

  saveSourceRowScope: (datasourceId, projectId, data) => request({
    url: `/v1/data-access/sources/${datasourceId}/row-scope`,
    method: 'PUT',
    params: { project_id: projectId },
    data,
  }),

  previewSourceRowScope: (datasourceId, projectId, data) => request({
    url: `/v1/data-access/sources/${datasourceId}/row-scope/preview`,
    method: 'POST',
    params: { project_id: projectId },
    data,
  }),

  listManagedRows: (datasourceId, tableName, params = {}) => request({
    url: `/v1/data-access/sources/${datasourceId}/managed-tables/${encodeURIComponent(tableName)}/rows`,
    method: 'GET',
    params,
  }),

  previewManagedRowRevisionRepair: (datasourceId, tableName, projectId) => request({
    url: `/v1/data-access/sources/${datasourceId}/managed-tables/${encodeURIComponent(tableName)}/revision-repair/preview`,
    method: 'POST',
    params: { project_id: projectId },
    silentError: true,
  }),

  applyManagedRowRevisionRepair: (datasourceId, tableName, projectId, data) => request({
    url: `/v1/data-access/sources/${datasourceId}/managed-tables/${encodeURIComponent(tableName)}/revision-repair/apply`,
    method: 'POST',
    params: { project_id: projectId },
    data,
    silentError: true,
  }),

  createManagedRow: (datasourceId, tableName, data) => request({
    url: `/v1/data-access/sources/${datasourceId}/managed-tables/${encodeURIComponent(tableName)}/rows`,
    method: 'POST',
    params: { project_id: data?.project_id },
    data,
  }),

  updateManagedRow: (datasourceId, tableName, rowKey, data) => request({
    url: `/v1/data-access/sources/${datasourceId}/managed-tables/${encodeURIComponent(tableName)}/rows/${encodeURIComponent(rowKey)}`,
    method: 'PATCH',
    params: { project_id: data?.project_id },
    data,
  }),

  deleteManagedRow: (datasourceId, tableName, rowKey, data) => request({
    url: `/v1/data-access/sources/${datasourceId}/managed-tables/${encodeURIComponent(tableName)}/rows/${encodeURIComponent(rowKey)}`,
    method: 'DELETE',
    params: { project_id: data?.project_id },
    data,
  }),

  applyManagedBatch: (datasourceId, tableName, data) => request({
    url: `/v1/data-access/sources/${datasourceId}/managed-tables/${encodeURIComponent(tableName)}/rows:batch`,
    method: 'POST',
    params: { project_id: data?.project_id },
    data,
  }),

  rollbackManagedBatch: (datasourceId, tableName, batchId, data) => request({
    url: `/v1/data-access/sources/${datasourceId}/managed-tables/${encodeURIComponent(tableName)}/batches/${encodeURIComponent(batchId)}/rollback`,
    method: 'POST',
    params: { project_id: data?.project_id },
    data,
  }),

  previewManagedReimport: (datasourceId, tableName, data) => request({
    url: `/v1/data-access/sources/${datasourceId}/managed-tables/${encodeURIComponent(tableName)}/reimport/preview`,
    method: 'POST',
    data,
  }),

  applyManagedReimport: (datasourceId, tableName, data) => request({
    url: `/v1/data-access/sources/${datasourceId}/managed-tables/${encodeURIComponent(tableName)}/reimport/apply`,
    method: 'POST',
    data,
  }),

  certifyDataSourceCdcCapabilities: (projectId, datasourceId, data) => request({
    url: `/v1/data-access/sources/${datasourceId}/cdc-capabilities/certify`,
    method: 'POST',
    params: { project_id: projectId },
    data,
  }),

  listRawFileRevisions: (datasourceId, params = {}) => request({
    url: `/v1/data-access/sources/${datasourceId}/raw-revisions`,
    method: 'GET',
    params,
  }),

  createChangeProposal: (data, projectId) => request({
    url: '/v1/data-access/changes',
    method: 'POST',
    data,
    params: { project_id: projectId },
  }),

  handleChange: (changeId, projectId, action) => request({ url: `/v1/data-access/changes/${changeId}/handle`, method: 'POST', params: { project_id: projectId, action } }),

  // CDC
  listCDCTasks: (params) => request({ url: '/v1/cdc/tasks', method: 'GET', params }),

  createCDCTask: (data) => request({ url: '/v1/cdc/tasks', method: 'POST', data }),

  startCDCTask: (taskId) => request({ url: `/v1/cdc/tasks/${taskId}/start`, method: 'POST' }),

  pauseCDCTask: (taskId) => request({ url: `/v1/cdc/tasks/${taskId}/pause`, method: 'POST' }),

  stopCDCTask: (taskId) => request({ url: `/v1/cdc/tasks/${taskId}/stop`, method: 'POST' }),
  // 类型/身份**自动改动清单**（谁、何时、从什么改成什么、为什么）——可审计
  listTypeChanges: (projectId, params = {}) => request({
    url: '/v1/data-access/type-changes',
    method: 'GET',
    params: { project_id: projectId, ...params }
  }),

  // 把一条自动改动**回滚**到改动前的值（回滚本身也写审计）
  rollbackTypeChange: (auditId, projectId) => request({
    url: `/v1/data-access/type-changes/${auditId}/rollback`,
    method: 'POST',
    params: { project_id: projectId }
  }),

  // 结构类字段（json/jsonb/array…）的展开草稿：读样本给出 json_extract 路径建议（只读，不写规则）
  structuredExpansionAdvice: (sourceId, projectId, data = {}) => request({
    url: `/v1/data-access/sources/${sourceId}/structured-expansion-advice`,
    method: 'POST',
    params: { project_id: projectId },
    data
  }),
}

// Keep chunks large enough to avoid hundreds of round trips, while keeping a
// bounded request size for the reverse proxy and a bounded number of workers.
const CHUNKED_UPLOAD_THRESHOLD = 8 * 1024 * 1024
const CHUNKED_UPLOAD_SIZE = 4 * 1024 * 1024
const CHUNKED_UPLOAD_CONCURRENCY = 4
const CHUNKED_UPLOAD_MAX_RETRIES = 2

function isRetryableChunkUploadError(error) {
  const status = Number(error?.response?.status || error?.status || 0)
  return !status || status === 408 || status === 429 || status >= 500
}

function waitBeforeChunkRetry(attempt) {
  return new Promise(resolve => setTimeout(resolve, 250 * (2 ** attempt)))
}

// 上传进度回调统一出口：调用方只传 params.onProgress，这里归一成
// { loaded, total, percent, fileName }，分片与直传两条路径共用同一份口径。
function createUploadProgressReporter(params = {}, file = {}, meta = {}) {
  const onProgress = typeof params?.onProgress === 'function' ? params.onProgress : null
  if (!onProgress) return () => {}
  const total = Number(file?.size || 0)
  let reportedPercent = -1
  return (loaded, extra = {}) => {
    const loadedBytes = total > 0
      ? Math.max(0, Math.min(Number(loaded || 0), total))
      : Math.max(0, Number(loaded || 0))
    const percent = total > 0 ? Math.round((loadedBytes / total) * 100) : 0
    reportedPercent = percent
    onProgress({
      loaded: loadedBytes,
      total,
      percent,
      fileName: file?.name || '',
      ...meta,
      ...extra,
    })
    return reportedPercent
  }
}

// 从上传参数里剥掉回调，避免它们被 axios 序列化进 query string
function uploadQueryParams(params = {}) {
  const { onProgress, onUploadProgress, ...rest } = params || {}
  return rest
}

async function uploadChunkWithRetry({ uploadId, chunkIndex, chunk, fileName }) {
  let lastError = null
  for (let attempt = 0; attempt <= CHUNKED_UPLOAD_MAX_RETRIES; attempt += 1) {
    try {
      const formData = new FormData()
      formData.append('file', chunk, `${fileName}.part-${chunkIndex}`)
      return await request({
        url: `/v1/files/chunked/chunk/${uploadId}`,
        method: 'POST',
        data: formData,
        params: { chunk_index: chunkIndex },
        timeout: 300000,
      })
    } catch (error) {
      lastError = error
      if (attempt >= CHUNKED_UPLOAD_MAX_RETRIES || !isRetryableChunkUploadError(error)) {
        throw error
      }
      await waitBeforeChunkRetry(attempt)
    }
  }
  throw lastError || new Error(t('分片 {0} 上传失败', [chunkIndex]))
}

async function uploadFileInChunks(projectId, file, params = {}) {
  const report = createUploadProgressReporter(params, file, { chunked: true })
  report(0)
  const initPayload = await request({
    url: '/v1/files/chunked/init',
    method: 'POST',
    params: {
      project_id: projectId,
      module: params.module,
      entity_type: params.entity_type,
      entity_id: params.entity_id,
      file_name: file.name,
      file_size: file.size,
      chunk_size: CHUNKED_UPLOAD_SIZE,
    },
    timeout: 300000,
  })
  const uploadId = initPayload?.upload_id
  const chunkSize = Number(initPayload?.chunk_size || CHUNKED_UPLOAD_SIZE)
  const totalChunks = Number(initPayload?.total_chunks || Math.ceil(file.size / chunkSize))
  if (!uploadId || !chunkSize || !totalChunks) {
    throw new Error(t('分片上传初始化失败'))
  }

  let nextChunkIndex = 0
  let completedChunks = 0
  const workerCount = Math.min(CHUNKED_UPLOAD_CONCURRENCY, totalChunks)
  const uploadWorker = async () => {
    while (nextChunkIndex < totalChunks) {
      const chunkIndex = nextChunkIndex
      nextChunkIndex += 1
      const start = chunkIndex * chunkSize
      const end = Math.min(start + chunkSize, file.size)
      await uploadChunkWithRetry({
        uploadId,
        chunkIndex,
        chunk: file.slice(start, end),
        fileName: file.name,
      })
      completedChunks += 1
      // 分片完成即报字节进度（4MiB 一跳），调用方据此画进度条
      report(Math.min(completedChunks * chunkSize, Number(file.size || 0)), {
        completed: completedChunks,
        totalChunks,
      })
      params.onProgressStep?.({ completed: completedChunks, total: totalChunks })
    }
  }
  await Promise.all(Array.from({ length: workerCount }, () => uploadWorker()))
  report(Number(file.size || 0), { completed: totalChunks, totalChunks, merging: true })

  const merged = await request({
    url: `/v1/files/chunked/merge/${uploadId}`,
    method: 'POST',
    timeout: 300000,
  })
  report(Number(file.size || 0), { completed: totalChunks, totalChunks, done: true })
  return merged
}

export const files = {
  upload: (projectId, file, params = {}) => {
    if (file?.size > CHUNKED_UPLOAD_THRESHOLD) {
      return uploadFileInChunks(projectId, file, params)
    }
    const report = createUploadProgressReporter(params, file)
    report(0)
    const formData = new FormData()
    formData.append('file', file)
    return request({
      url: '/v1/files/upload',
      method: 'POST',
      data: formData,
      params: { project_id: projectId, ...uploadQueryParams(params) },
      // 走这里的是 ≤8MiB 的小文件（大文件走上面的分片），慢网下也别用 30s 兜不住。
      timeout: 180000,
      onUploadProgress: (event) => report(event?.loaded || 0),
    }).then((response) => {
      report(Number(file?.size || 0), { done: true })
      return response
    })
  },

  list: (projectId, params = {}) => request({
    url: '/v1/files',
    method: 'GET',
    params: { project_id: projectId, ...params },
  }),

  listUploaded: (projectId, params = {}) => request({
    url: '/v1/my-files',
    method: 'GET',
    params: {
      project_id: projectId,
      source: 'uploaded',
      page_size: 100,
      ...params,
    },
  }),

  delete: (fileId) => request({
    url: `/v1/files/${encodeURIComponent(fileId)}`,
    method: 'DELETE',
  }),

  getIntakePlan: (fileId, projectId) => request({
    url: `/v1/files/${encodeURIComponent(fileId)}/intake-plan`,
    method: 'GET',
    params: { project_id: projectId },
  }),

  buildIntakePlan: (fileId, projectId, data = {}) => request({
    url: `/v1/files/${encodeURIComponent(fileId)}/intake-plan`,
    method: 'POST',
    data: { project_id: projectId, ...data },
  }),

  executeIntakePlan: (fileId, projectId, data = {}) => request({
    url: `/v1/files/${encodeURIComponent(fileId)}/intake-plan/execute`,
    method: 'POST',
    data: { project_id: projectId, ...data },
  }),
}

// ========== Ontology API ==========
export const ontology = {
  listModels: (projectId, params, config = {}) => request({ url: '/v1/ontology/', method: 'GET', params: { project_id: projectId, ...params }, ...config }),

  // Graph reads are already single-flight in the ontology store. Never reuse a completed snapshot for a report refresh.
  getModel: (projectId, modelId) => request({ url: `/v1/ontology/${modelId}`, method: 'GET', cacheTtlMs: 0, params: { project_id: projectId } }),

  getStructuredGraph: (projectId, modelId) => request({
    url: `/v1/ontology/${modelId}/structured/graph`,
    method: 'GET',
    params: { project_id: projectId },
  }),

  getReleasePackage: (projectId, modelId) => request({ url: `/v1/ontology/${modelId}/release-package`, method: 'GET', params: { project_id: projectId } }),

  // 供应用平台和外部消费者读取明确版本绑定的本体契约。
  getRegistry: (projectId, modelId, params = {}) => request({
    url: `/v1/ontology/${modelId}/registry`,
    method: 'GET',
    params: { project_id: projectId, ...params },
  }),

  getServiceCatalog: (projectId, modelId, ontologyVersionId) => request({
    url: `/v1/ontology/${modelId}/services/catalog`,
    method: 'GET',
    params: { project_id: projectId, ontology_version_id: ontologyVersionId },
  }),

  getExternalRegistryPackage: (projectId, modelId, ontologyVersionId, params = {}) => request({
    url: `/v1/ontology/${modelId}/services/versions/${ontologyVersionId}/package`,
    method: 'GET',
    params: { project_id: projectId, ...params },
  }),

  getMcpServiceEndpoint: (projectId, modelId, ontologyVersionId, params = {}) => ({
    path: `/api/v1/ontology/${modelId}/services/versions/${ontologyVersionId}/mcp?project_id=${encodeURIComponent(projectId)}&environment_key=${encodeURIComponent(params.environment_key || 'default')}`,
  }),

  invokeOntologyActionService: (projectId, modelId, ontologyVersionId, actionKey, data) => request({
    url: `/v1/ontology/${modelId}/services/versions/${ontologyVersionId}/actions/${encodeURIComponent(actionKey)}:invoke`,
    method: 'POST',
    params: { project_id: projectId },
    data,
  }),

  runOntologyFunctionService: (projectId, modelId, ontologyVersionId, functionKey, data) => request({
    url: `/v1/ontology/${modelId}/services/versions/${ontologyVersionId}/functions/${encodeURIComponent(functionKey)}:run`,
    method: 'POST',
    params: { project_id: projectId },
    data,
  }),

  // 本体管理器控制面：所有消费者必须绑定明确的已发布版本。
  listManagerBindings: (projectId, modelId) => request({
    url: `/v1/ontology/${modelId}/manager/bindings`,
    method: 'GET',
    params: { project_id: projectId },
    silentError: true,
  }),

  saveManagerBinding: (projectId, modelId, data) => request({
    url: `/v1/ontology/${modelId}/manager/bindings`,
    method: 'POST',
    params: { project_id: projectId },
    data,
  }),

  setManagerBindingStatus: (projectId, modelId, bindingId, data) => request({
    url: `/v1/ontology/${modelId}/manager/bindings/${bindingId}/status`,
    method: 'PATCH',
    params: { project_id: projectId },
    data,
  }),

  createConsumerServiceKey: (projectId, modelId, bindingId, data) => request({
    url: `/v1/ontology/${modelId}/manager/bindings/${bindingId}/service-keys`,
    method: 'POST',
    params: { project_id: projectId },
    data,
  }),

  listManagerDistributions: (projectId, modelId) => request({
    url: `/v1/ontology/${modelId}/manager/distributions`,
    method: 'GET',
    params: { project_id: projectId },
    silentError: true,
  }),

  createManagerDistribution: (projectId, modelId, data) => request({
    url: `/v1/ontology/${modelId}/manager/distributions`,
    method: 'POST',
    params: { project_id: projectId },
    data,
  }),

  setManagerDistributionStatus: (projectId, modelId, subscriptionId, data) => request({
    url: `/v1/ontology/${modelId}/manager/distributions/${subscriptionId}/status`,
    method: 'PATCH',
    params: { project_id: projectId },
    data,
  }),

  deliverManagerDistribution: (projectId, modelId, subscriptionId, preview = true) => request({
    url: `/v1/ontology/${modelId}/manager/distributions/${subscriptionId}/deliver`,
    method: 'POST',
    params: { project_id: projectId, preview },
  }),

  getManagerImpact: (projectId, modelId, params = {}) => request({
    url: `/v1/ontology/${modelId}/manager/impact`,
    method: 'GET',
    params: { project_id: projectId, ...params },
    silentError: true,
  }),

  getActionViews: (projectId, modelId, params) => request({
    url: `/v1/ontology/${modelId}/manager/action-views`, method: 'GET', params: { project_id: projectId, ...params },
  }),
  invokeActionView: (projectId, modelId, versionId, data) => request({
    url: `/v1/ontology/${modelId}/manager/action-views/${versionId}/invoke`, method: 'POST', params: { project_id: projectId }, data,
  }),
  listManagerBlueprints: (projectId, modelId) => request({
    url: `/v1/ontology/${modelId}/manager/blueprints`,
    method: 'GET',
    params: { project_id: projectId },
    silentError: true,
  }),

  createManagerBlueprint: (projectId, modelId, data) => request({
    url: `/v1/ontology/${modelId}/manager/blueprints`,
    method: 'POST',
    params: { project_id: projectId },
    data,
  }),

  createManagerBlueprintVersion: (projectId, modelId, blueprintId, data) => request({
    url: `/v1/ontology/${modelId}/manager/blueprints/${blueprintId}/versions`,
    method: 'POST',
    params: { project_id: projectId },
    data,
  }),

  publishManagerBlueprintVersion: (projectId, modelId, blueprintId, versionId) => request({
    url: `/v1/ontology/${modelId}/manager/blueprints/${blueprintId}/versions/${versionId}/publish`,
    method: 'POST',
    params: { project_id: projectId },
  }),

  listManagerInvocations: (projectId, modelId, params = {}) => request({
    url: `/v1/ontology/${modelId}/manager/invocations`,
    method: 'GET',
    params: { project_id: projectId, ...params },
    silentError: true,
  }),

  invokeManagerCapability: (projectId, modelId, data) => request({
    url: `/v1/ontology/${modelId}/manager/capabilities/invoke`,
    method: 'POST',
    params: { project_id: projectId },
    data,
  }),

  inspectExternalSync: (projectId, ontologyId, data) => request({
    url: `/v1/ontology/${ontologyId}/external-sync/inspect`,
    method: 'POST',
    params: { project_id: projectId },
    data,
  }),

  applyExternalSync: (projectId, ontologyId, data) => request({
    url: `/v1/ontology/${ontologyId}/external-sync/apply`,
    method: 'POST',
    params: { project_id: projectId },
    data,
  }),

  getExternalSyncState: (projectId, ontologyId, params = {}) => request({
    url: `/v1/ontology/${ontologyId}/external-sync/state`,
    method: 'GET',
    params: { project_id: projectId, ...params },
    silentError: true,
  }),

  ensureWorkspace: (projectId) => request({
    url: '/v1/ontology/ensure-workspace',
    method: 'POST',
    params: { project_id: projectId },
  }),

  createModel: (projectId, data) => request({ url: '/v1/ontology/generate', method: 'POST', params: { project_id: projectId }, data }),

  updateModel: (projectId, modelId, data) => request({ url: `/v1/ontology/${modelId}`, method: 'PUT', params: { project_id: projectId }, data }),

  /** 读取已保存的图谱布局（用户 2026-09-29）：老模型刷新应始终回到用户自己的布局。 */
  getCompositionDrafts: (projectId, modelId) => request({
    url: `/v1/ontology/${modelId}/composition-drafts`, method: 'GET', params: { project_id: projectId },
  }),
  getLayout: (projectId, modelId, params = {}) => request({
    url: `/v1/ontology/${modelId}/layout`,
    method: 'GET',
    params: { project_id: projectId, ...params },
  }),
  /** 保存图谱布局。`viewKey` 区分显示模式：关系图谱 default / 业务流程 process（2026-11-25）。 */
  saveLayout: (projectId, modelId, layout, viewKey = 'default') => {
    // 用户 2026-09-29：节点坐标必须存成**字典**（id → {x,y}）——后端读取端是 _as_dict(node_positions)，
    // 而图组件导出的是数组 [{id,x,y}]，直接存会退化成空对象（真机表现：保存了刷新还是自动布局）。
    const raw = layout || {}
    const nodes = Array.isArray(raw.nodes)
      ? Object.fromEntries(raw.nodes
        .filter(item => item && item.id)
        .map(item => [String(item.id), { x: Number(item.x) || 0, y: Number(item.y) || 0 }]))
      : (raw.nodes && typeof raw.nodes === 'object' ? raw.nodes : {})
    return request({
      url: `/v1/ontology/${modelId}/layout`,
      method: 'PUT',
      params: { project_id: projectId, view_key: viewKey || 'default' },
      data: { ...raw, nodes },
      // 画布自动保存是后台动作：失败由调用方记录（手动保存会自己 message.error），
      // 不要让数据库并发错误直接弹成全局红色 toast。
      silentError: true,
    })
  },

  deleteModel: (projectId, modelId) => request({ url: `/v1/ontology/${modelId}`, method: 'DELETE', params: { project_id: projectId } }),

  deleteAllMappingRules: (projectId, ontologyId) => request({
    url: `/v1/ontology/${ontologyId}/mapping-rules/delete-all`,
    method: 'POST',
    params: { project_id: projectId },
  }),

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
    // 大项目的质量摘要包含身份/关系数据面审计，服务端已加时间预算，这里留出余量。
    timeout: 60000,
  }),

  getWorkbenchChecks: (ontologyId, projectId, params = {}) => request({
    url: `/v1/ontology/${ontologyId}/workbench-checks`,
    method: 'GET',
    params: { project_id: projectId, ...params },
    silentError: true,
    noCache: true,
    timeout: 15000,
  }),

  startWorkbenchCheck: (ontologyId, projectId, acknowledgeActiveAi = false) => request({
    url: `/v1/ontology/${ontologyId}/workbench-checks`,
    method: 'POST',
    params: { project_id: projectId, details: true, acknowledge_active_ai: acknowledgeActiveAi },
    silentError: true,
  }),

  getWorkbenchCheckActivity: projectId => request({
    url: '/v1/ontology/workbench-check-activity',
    method: 'GET',
    params: { project_id: projectId },
    silentError: true,
    noCache: true,
  }),

  setWorkbenchIssueDisposition: (ontologyId, data, projectId) => request({
    url: `/v1/ontology/${ontologyId}/workbench-issue-dispositions`,
    method: 'POST',
    params: { project_id: projectId },
    data,
  }),

  getGovernanceTodos: (ontologyId, projectId, params = {}) => request({
    url: `/v1/ontology/${ontologyId}/governance-todos`,
    method: 'GET',
    params: { project_id: projectId, ...params },
    timeout: 60000,
  }),

  getModelingDecisionTrace: (ontologyId, projectId) => request({
    url: `/v1/ontology/${ontologyId}/modeling-decision-trace`,
    method: 'GET',
    params: { project_id: projectId },
  }),

  getWorkbenchCoverageSummary: (ontologyId, projectId) => request({
    url: `/v1/ontology/${ontologyId}/workbench-coverage`,
    method: 'GET',
    params: { project_id: projectId },
    noCache: true,
  }),

  getWorkbenchQuestionSummary: (ontologyId, projectId) => request({
    url: `/v1/ontology/${ontologyId}/workbench-questions`,
    method: 'GET',
    params: { project_id: projectId },
  }),

  getVersions: (projectId, modelId, params = {}) => request({
    url: `/v1/ontology/${modelId}/versions`,
    method: 'GET',
    params: { project_id: projectId, ...params },
    silentError: true,
    // 每个版本都要核对来源 schema/数据指纹，版本多的项目会明显慢于默认 30s。
    timeout: 60000,
  }),

  getVersionSnapshot: (projectId, modelId, versionId, params = {}) => request({
    url: `/v1/ontology/${modelId}/versions/${encodeURIComponent(versionId)}`,
    method: 'GET',
    params: { project_id: projectId, ...params },
  }),

  getVersionDiff: (projectId, modelId, compareVersion, compareVersionId = null, params = {}) => request({
    url: `/v1/ontology/${modelId}/diff`,
    method: 'GET',
    params: {
      project_id: projectId,
      compare_version: compareVersion,
      ...(compareVersionId ? { compare_version_id: compareVersionId } : {}),
      ...params,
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
    // 回退要重建本体（数百属性）+ 重建映射规则版本，实测服务端 ~40s，默认 30s 会超时误报"回滚失败"。
    timeout: 120000,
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

  listReleaseCandidates: (projectId, modelId) => request({
    url: `/v1/ontology/${modelId}/release-candidates`,
    method: 'GET',
    params: { project_id: projectId },
    timeout: 60000,
  }),

  getNextReleaseVersion: (projectId, modelId) => request({
    url: `/v1/ontology/${modelId}/next-release-version`, method: 'GET', params: { project_id: projectId },
  }),

  getLifecycleSummary: (projectId, modelId) => request({
    url: `/v1/ontology/${modelId}/lifecycle-summary`,
    method: 'GET',
    cacheTtlMs: 0, // 只合并进行中的同范围读取，不跨草稿状态复用上一次比对结果。
    params: { project_id: projectId },
    timeout: 60000,
  }),

  // 回退记录（只含元数据）。刻意不复用 getVersions({ include_checkpoints }) —— 那条会把每个版本的
  // model_snapshot 全量带出（实测 40MB+，含 checkpoint 翻倍到 80MB、逼近 30s 超时）。
  getRollbackRecords: (projectId, modelId) => request({
    url: `/v1/ontology/${modelId}/rollback-records`,
    method: 'GET',
    params: { project_id: projectId },
    silentError: true,
  }),

  listRevisions: (projectId, ontologyId, params = {}) => request({
    url: `/v1/ontology/${ontologyId}/revisions`,
    method: 'GET',
    params: { project_id: projectId, ...params },
  }),

  listMappingBundles: (projectId, ontologyId) => request({
    url: `/v1/ontology/${ontologyId}/mapping-bundles`,
    method: 'GET',
    projectId,
    params: { project_id: projectId },
  }),

  getRevision: (projectId, ontologyId, revisionId) => request({
    url: `/v1/ontology/${ontologyId}/revisions/${revisionId}`,
    method: 'GET',
    params: { project_id: projectId },
  }),

  commitRevision: (projectId, ontologyId, data = {}) => request({
    url: `/v1/ontology/${ontologyId}/revisions/commit`,
    method: 'POST',
    params: { project_id: projectId },
    data,
  }),

  exportOntology: (projectId, ontologyId, format = 'zip') => request({
    url: `/v1/ontology/${ontologyId}/export`,
    method: 'GET',
    params: { project_id: projectId, format },
    responseType: 'blob',
  }),

  previewIdentityRebuild: (projectId, ontologyId, candidateId) => request({ method: 'GET', url: `/v1/ontology/${ontologyId}/identity-rebuild`, params: { project_id: projectId, candidate_id: candidateId || undefined } }),
  acceptIdentityRebuild: (projectId, ontologyId, data) => request({ method: 'POST', url: `/v1/ontology/${ontologyId}/identity-rebuild`, params: { project_id: projectId }, data }),
  requestIdentityMigration: (projectId, candidateId) => request({ method: 'POST', url: `/v1/ontology/release-candidates/${candidateId}/identity-migrations`, params: { project_id: projectId } }),
  readIdentityMigration: (projectId, id, after = 0) => request({ method: 'GET', url: `/v1/ontology/identity-migrations/${id}`, params: { project_id: projectId, after, limit: 50 } }),
  approveIdentityMigration: (projectId, id, fingerprint, targetCoverageConfirmed) => request({ method: 'POST', url: `/v1/ontology/identity-migrations/${id}/approve-aliases`, params: { project_id: projectId }, data: { fingerprint, target_coverage_confirmed: targetCoverageConfirmed } }),
  exportLineageSpec: (projectId, ontologyId) => request({
    url: `/v1/ontology/${ontologyId}/lineage/spec`,
    method: 'GET',
    params: { project_id: projectId },
    responseType: 'blob',
    silentError: true,
    timeout: 120000,
  }),

  prepareInstanceLineageDownload: (projectId, ontologyId) => request({
    url: `/v1/ontology/${ontologyId}/lineage/instances/ticket`, method: 'POST',
    params: { project_id: projectId }, silentError: true, timeout: 120000,
  }),

  exportInstanceLineage: (projectId, ontologyId, params = {}) => request({
    url: `/v1/ontology/${ontologyId}/lineage/instances`,
    method: 'GET',
    params: { project_id: projectId, ...params },
    responseType: 'blob',
    silentError: true,
    // A healthy NDJSON stream can run longer than five minutes on large sources.
    timeout: 0,
  }),

  // 本体迁移包：用于内外网迁移/拷贝，只含本体（本体模型 + 字段映射 + 数据映射 + 数据来源配置与原件）
  exportOntologyPackage: (projectId, ontologyId, params = {}) => request({
    url: '/v1/ontology/package/export',
    method: 'GET',
    params: { project_id: projectId, ontology_id: ontologyId, ...params },
    responseType: 'blob',
    // 用户 2026-10-20：大包（原件+业务行）导出会超过全局 30 秒，单独给足时间。
    timeout: 300000,
  }),

  createOntologyPackageExportJob: (projectId, ontologyId, params = {}) => request({
    url: '/v1/ontology/package/export-jobs',
    method: 'POST',
    params: { project_id: projectId, ontology_id: ontologyId, ...params },
  }),

  inspectOntologyPackage: (file, packagePassword = '') => {
    const fd = new FormData()
    fd.append('file', file)
    if (packagePassword) fd.append('package_password', packagePassword)
    return request({
      url: '/v1/ontology/package/inspect',
      method: 'POST',
      data: fd,
      // 用户 2026-10-20：26MB 加密包解密+解压需要时间，不能按全局 30 秒掐。
      timeout: 120000,
      timeoutMessage: t('迁移包预检耗时较长，请稍后重试'),
    })
  },

  importOntologyPackage: (file, { packagePassword = '', projectName = '', targetProjectId = 0, sections = '' } = {}) => {
    const fd = new FormData()
    fd.append('file', file)
    if (packagePassword) fd.append('package_password', packagePassword)
    if (projectName) fd.append('project_name', projectName)
    if (targetProjectId) fd.append('target_project_id', String(targetProjectId))
    if (sections) fd.append('sections', sections)
    return request({
      url: '/v1/ontology/package/import',
      method: 'POST',
      data: fd,
      // 用户 2026-10-20：导入是同步长事务（真机实测大包 17s 事务 + 后台编译已移出），
      // 全局 30 秒会把它误判成失败；这里单独给 5 分钟。
      timeout: 300000,
      timeoutMessage: t('迁移包仍在后台导入中：请勿重复提交，稍后刷新项目列表确认新项目是否已创建'),
    })
  },

  getReleaseDestinations: (projectId, candidateId) => request({
    url: `/v1/ontology/release-candidates/${candidateId}/destination-status`,
    params: { project_id: projectId }, timeout: 120000,
  }),
  initializeReleaseDestination: (projectId, candidateId, targetId, fingerprint) => request({
    url: `/v1/ontology/release-candidates/${candidateId}/destinations/${targetId}/initialize`,
    method: 'POST', params: { project_id: projectId, fingerprint }, timeout: 180000,
  }),

  publishWorkingCopy: (projectId, modelId, data) => request({
    url: `/v1/ontology/${modelId}/publish-current`,
    timeout: 120000,
    method: 'POST',
    params: { project_id: projectId },
    data,
  }),

  createReleaseCandidate: (projectId, modelId, versionData) => request({
    url: `/v1/ontology/${modelId}/release-candidates`,
    method: 'POST',
    timeout: 120000,
    params: {
      project_id: projectId,
      version: versionData.version,
      ...(versionData.description ? { description: versionData.description } : {}),
    },
  }),

  confirmReleaseCandidate: (projectId, candidateId, comment = '', binding = null) => request({
    url: `/v1/ontology/release-candidates/${candidateId}/confirm`,
    method: 'POST',
    params: { project_id: projectId, ...(comment ? { comment } : {}) },
    ...(binding ? { data: binding } : {}),
  }),

  confirmAndPublishReleaseCandidate: (projectId, candidateId, binding = null) => request({
    url: `/v1/ontology/release-candidates/${candidateId}/confirm-and-publish`,
    method: 'POST',
    params: { project_id: projectId },
    ...(binding ? { data: binding } : {}),
  }),

  publishReleaseCandidate: (projectId, candidateId, binding = null) => request({
    url: `/v1/ontology/release-candidates/${candidateId}/publish`,
    method: 'POST',
    params: { project_id: projectId },
    ...(binding ? { data: binding } : {}),
  }),

  cancelReleaseCandidate: (projectId, candidateId) => request({
    url: `/v1/ontology/release-candidates/${candidateId}/cancel`,
    method: 'POST',
    params: { project_id: projectId },
  }),

  runReleaseValidation: (projectId, candidateId, data = {}) => request({
    url: `/v1/ontology/release-candidates/${candidateId}/validations`,
    method: 'POST',
    params: { project_id: projectId },
    data,
  }),

  listValidationSnapshots: (projectId, candidateId) => request({
    url: `/v1/ontology/release-candidates/${candidateId}/validation-snapshots`,
    method: 'GET',
    params: { project_id: projectId },
    silentError: true,
  }),

  // 版本治理界面使用的语义别名；底层请求合同与 listValidationSnapshots 相同。
  validationSnapshots: (projectId, candidateId) => request({
    url: `/v1/ontology/release-candidates/${candidateId}/validation-snapshots`,
    method: 'GET',
    params: { project_id: projectId },
    silentError: true,
  }),

  getValidationSnapshot: (projectId, snapshotId) => request({
    url: `/v1/ontology/release-validation-snapshots/${snapshotId}`,
    method: 'GET',
    params: { project_id: projectId },
    silentError: true,
  }),

  listValidationFindings: (projectId, snapshotId, params = {}) => request({
    url: `/v1/ontology/release-validation-snapshots/${snapshotId}/findings`,
    method: 'GET',
    params: { project_id: projectId, ...params },
    silentError: true,
  }),

  createReleaseWaiver: (projectId, candidateId, data) => request({
    url: `/v1/ontology/release-candidates/${candidateId}/waivers`,
    method: 'POST',
    params: { project_id: projectId },
    data,
  }),

  getReleaseWaiver: (projectId, waiverId) => request({
    url: `/v1/ontology/release-waivers/${waiverId}`,
    method: 'GET',
    params: { project_id: projectId },
    silentError: true,
  }),

  revokeReleaseWaiver: (projectId, waiverId, data) => request({
    url: `/v1/ontology/release-waivers/${waiverId}/revoke`,
    method: 'POST',
    params: { project_id: projectId },
    data,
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

  // `options` 是可选的第 5 个参数：调用方自己会给出更贴切的报错时传 `{ silentError: true }`，
  // 免得同一次动作冒出两条一样的提示（不传时行为与以前完全一致）。
  updateClass: (projectId, ontologyId, className, data, options = {}) => sendIdentityEdit({
    url: `/v1/ontology/${ontologyId}/classes/${encodeURIComponent(className)}`,
    method: 'PUT',
    params: { project_id: projectId },
    data,
    ...options,
  }),

  previewClassIdentityImpact: (projectId, ontologyId, className, data) => request({
    url: `/v1/ontology/${ontologyId}/classes/${encodeURIComponent(className)}/identity-impact`,
    method: 'POST', params: { project_id: projectId }, data,
  }),
  validateClassIdentityRule: (projectId, ontologyId, className, data, options = {}) => request({
    url: `/v1/ontology/${ontologyId}/classes/${encodeURIComponent(className)}/identity-rule/validate`,
    method: 'POST',
    params: { project_id: projectId },
    data,
    ...options,
  }),

  // 项目级身份规则校验：校验只依赖 identity_rule + source_refs 与项目受控样本，不读本体模型。
  // 1:1 直映建模首次写入时项目可能还没有本体工作副本（写入侧会懒创建），
  // 走 {ontology_id} 路径会因拿不到 ontologyId 而无法校验身份样本。
  validateProjectIdentityRule: (projectId, data) => request({
    url: '/v1/ontology/identity-rule/validate',
    method: 'POST',
    params: { project_id: projectId },
    data,
  }),

  getClass: (projectId, ontologyId, className) => request({
    url: `/v1/ontology/${ontologyId}/classes/${encodeURIComponent(className)}`,
    method: 'GET',
    params: { project_id: projectId },
    silentError: true,
  }),

  deleteClass: (projectId, ontologyId, className) => request({
    url: `/v1/ontology/${ontologyId}/classes/${encodeURIComponent(className)}`,
    method: 'DELETE',
    params: { project_id: projectId }
  }),

  batchDeleteOntology: (projectId, ontologyId, data) => request({
    url: `/v1/ontology/${ontologyId}/batch-delete`,
    method: 'POST',
    params: { project_id: projectId },
    data
  }),

  // 删除前影响面（2026-10-09）：级联会带走什么、显式清什么、什么保留。只读。
  getDeletionImpact: (projectId, ontologyId) => request({
    url: `/v1/ontology/${ontologyId}/deletion-impact`,
    method: 'GET',
    params: { project_id: projectId },
  }),

  // ========== 本体锁定（加锁 / 解锁 / 清单）==========
  // 口径：docs/architecture/2026-10-01-本体锁定与写门禁口径.md。
  // target_type: domain | entity | attribute | relationship；
  // target_key: 域键 / 对象键 / `对象键.属性键` / 关系键。
  // 解锁只有这条 REST 路径（Harness 不注册解锁工具，AI 无权解锁）；
  // 项目作用域走查询参数 project_id —— 缺了会 403「缺少项目作用域」。
  listLocks: (projectId, ontologyId) => request({
    url: `/v1/ontology/${ontologyId}/locks`,
    method: 'GET',
    params: { project_id: projectId },
  }),

  lockTargets: (projectId, ontologyId, data) => request({
    url: `/v1/ontology/${ontologyId}/locks`,
    method: 'POST',
    params: { project_id: projectId },
    data,
  }),

  unlockTargets: (projectId, ontologyId, data) => request({
    url: `/v1/ontology/${ontologyId}/locks/unlock`,
    method: 'POST',
    params: { project_id: projectId },
    data,
  }),

  // ========== 建模草稿（AI 通道：声明式草稿 → 编译预览 → 落库）==========
  // 口径：docs/architecture/2026-10-01-建模草稿与编译器口径.md。
  // **人为前提是「手动建模画布」**（拖拽编辑 + 它自己的 manual-canvas-preview/commit），
  // 这里只留前端需要的两件事：确定性生成（画布预填）与前置扫描（范围与异常）。
  // 草稿的读写/预览/落库是 AI 工具 `manage_modeling_draft` 与 REST 的事，界面上不再单开一个面。
  generateModelingDraft: (projectId, ontologyId, data = {}) => request({
    url: `/v1/ontology/${ontologyId}/modeling-drafts/generate`,
    method: 'POST',
    params: { project_id: projectId },
    data: { project_id: projectId, ...data },
  }),

  // 建模前置扫描（只读，零 LLM）：排除候选 / 结构异常 / 可机械直映 / 需判断清单
  modelingPrescan: (projectId, data = {}) => request({
    url: '/v1/ontology/modeling-prescan',
    method: 'POST',
    params: { project_id: projectId },
    data: { project_id: projectId, ...data },
  }),

  // 建模决策清单（只读，零 LLM）：扫描判据 + 草稿里已持久化的裁决，按 target 合并后返回。
  // 契约见 backend/services/modeling_decisions.py：一份清单、两个生产者（扫描 / 画布 AI 建议）、
  // 一个裁决面。ontology_id 是 query 参数（后端签名如此），裁决结果回写到草稿 payload.decisions。
  // includeAdvice=true 才并入画布 AI 建议；默认**只读指纹缓存**（不烧模型），
  // forceAdvice=true 才按当前结构重新生成（一次模型调用，界面要给得起等待）。
  listModelingDecisions: (projectId, data = {}) => request({
    url: '/v1/ontology/modeling-decisions',
    method: 'POST',
    params: { project_id: projectId, ontology_id: Number(data.ontologyId || 0) },
    data: {
      project_id: projectId,
      datasource_ids: (data.datasourceIds || []).map(Number).filter(Boolean),
      max_tables: Number(data.maxTables || 0),
      include_advice: Boolean(data.includeAdvice),
      force_advice: Boolean(data.forceAdvice),
    },
  }),

  // 逐批建模（walkthrough）：状态、批次、逐项裁决、确认本批。
  // 口径见 docs/architecture/2026-10-27-逐批建模与人机确认工作流.md
  createModelingWalkthrough: (projectId, data = {}) => request({
    url: '/v1/ontology/modeling-walkthroughs',
    method: 'POST',
    params: { project_id: projectId },
    data: {
      project_id: Number(projectId || 0),
      ontology_id: Number(data.ontologyId || 0),
      dimension: data.dimension || 'source',
      batch_size: Number(data.batchSize || 4),
      scope: data.scope || {},
    },
  }),
  listModelingWalkthroughs: (projectId, params = {}) => request({
    url: '/v1/ontology/modeling-walkthroughs',
    method: 'GET',
    params: { project_id: Number(projectId || 0), status: params.status || '' },
  }),
  getModelingWalkthrough: (projectId, walkthroughId, params = {}) => request({
    url: `/v1/ontology/modeling-walkthroughs/${encodeURIComponent(walkthroughId)}`,
    method: 'GET',
    silentBusinessError: true,
    params: { project_id: Number(projectId || 0), batch_no: Number(params.batchNo || 0) },
  }),
  stageModelingWalkthroughItems: (projectId, walkthroughId, items) => request({
    url: `/v1/ontology/modeling-walkthroughs/${encodeURIComponent(walkthroughId)}/stage-items`,
    method: 'POST',
    data: { project_id: Number(projectId || 0), items: items || [] },
  }),
  resolveModelingWalkthroughItems: (projectId, walkthroughId, decisions) => request({
    url: `/v1/ontology/modeling-walkthroughs/${encodeURIComponent(walkthroughId)}/resolve-items`,
    method: 'POST',
    data: { project_id: Number(projectId || 0), decisions: decisions || [] },
  }),
  commitModelingWalkthroughBatch: (projectId, walkthroughId) => request({
    url: `/v1/ontology/modeling-walkthroughs/${encodeURIComponent(walkthroughId)}/commit-batch`,
    method: 'POST',
    data: { project_id: Number(projectId || 0) },
  }),
  advanceModelingWalkthrough: (projectId, walkthroughId) => request({
    url: `/v1/ontology/modeling-walkthroughs/${encodeURIComponent(walkthroughId)}/advance`,
    method: 'POST',
    data: { project_id: Number(projectId || 0) },
  }),
  closeModelingWalkthrough: (projectId, walkthroughId, status = 'paused') => request({
    url: `/v1/ontology/modeling-walkthroughs/${encodeURIComponent(walkthroughId)}/close`,
    method: 'POST',
    data: { project_id: Number(projectId || 0), status },
  }),

  // 保存建模草稿（决策清单的裁决也走这里）：payload.decisions 落库后即成写门禁的对象边界依据
  // （backend/services/ontology_modeling_draft.py 的 _attach_object_decisions_from_decision_list）。
  saveModelingDraft: (projectId, ontologyId, data = {}) => request({
    url: `/v1/ontology/${ontologyId}/modeling-drafts`,
    method: 'POST',
    params: { project_id: projectId },
    data: {
      project_id: projectId,
      ontology_id: Number(ontologyId || 0),
      draft_key: data.draftKey || 'modeling-draft',
      title: data.title || '',
      payload: data.payload || {},
      merge: data.merge !== false,
      replace: Boolean(data.replace),
      // 乐观并发（CAS）：>0 时后端要求草稿 revision 一致，否则 409 拒写
      expected_revision: Number(data.expectedRevision || 0),
    },
    // 冲突是可修复的业务分支（调用方会重读合并重试），不要弹全局红条
    silentBusinessError: data.silentBusinessError === true,
  }),

  // 读回建模草稿正文与最近一次编译结论
  // `silentBusinessError`（2026-10-19）：读草稿是画布打开/自动保存前的**探测**动作，
  // 调用方自己按"没读到就按空草稿继续"处理（后端也已改成返回空壳）；即使遇到业务错误，
  // 也不该由全局拦截器抢着弹一条红 toast（用户报的「草稿不存在」就是这里漏出来的）。
  readModelingDraft: (projectId, ontologyId, data = {}) => request({
    url: `/v1/ontology/${ontologyId}/modeling-drafts/read`,
    method: 'POST',
    params: { project_id: projectId },
    silentBusinessError: true,
    data: {
      project_id: projectId,
      ontology_id: Number(ontologyId || 0),
      draft_key: data.draftKey || 'modeling-draft',
    },
  }),

  // 编译预览（只读）：诊断 + 将新增/修改什么 + 与当前本体的 diff
  previewModelingDraft: (projectId, ontologyId, data = {}) => request({
    url: `/v1/ontology/${ontologyId}/modeling-drafts/preview`,
    method: 'POST',
    params: { project_id: projectId },
    // 同 read：预览失败由画布的 `compilePreviewForCanvas` 自己降级，不弹全局红条
    silentBusinessError: true,
    data: {
      project_id: projectId,
      ontology_id: Number(ontologyId || 0),
      draft_key: data.draftKey || 'modeling-draft',
    },
  }),

  // 建模前置扫描（只读、零 LLM）：排除候选 / 可机械直映 / 需要判断的表。
  // 画布「建模路线」第一步用它，替代"让用户自己在星云里一张张挑"。
  prescanModeling: (projectId, data = {}) => request({
    url: '/v1/ontology/modeling-prescan',
    method: 'POST',
    silentBusinessError: true,
    data: {
      project_id: Number(projectId || 0),
      datasource_ids: (data.datasourceIds || []).map(Number).filter(Boolean),
      max_tables: Number(data.maxTables || 0),
    },
  }),

  // 确定性生成对象草稿（零 LLM）：把"可机械直映"的表直接写成草稿对象
  generateModelingDraft: (projectId, ontologyId, data = {}) => request({
    url: `/v1/ontology/${ontologyId}/modeling-drafts/generate`,
    method: 'POST',
    params: { project_id: projectId },
    data: {
      project_id: projectId,
      ontology_id: Number(ontologyId || 0),
      draft_key: data.draftKey || 'modeling-draft',
      title: data.title || '',
      table_names: data.tableNames || [],
      datasource_ids: (data.datasourceIds || []).map(Number).filter(Boolean),
      dispositions: data.dispositions || ['mechanical_direct'],
      domain: data.domain || '',
      include_system_fields: Boolean(data.includeSystemFields),
      max_tables: Number(data.maxTables || 0),
    },
  }),

  // 编译通过后落库（复用画布确定性写入：范围门禁、本体锁定、写后收尾）
  applyModelingDraft: (projectId, ontologyId, data = {}) => sendIdentityEdit({
    url: `/v1/ontology/${ontologyId}/modeling-drafts/apply`,
    method: 'POST',
    params: { project_id: projectId },
    data: {
      project_id: projectId,
      ontology_id: Number(ontologyId || 0),
      draft_key: data.draftKey || 'modeling-draft',
      allow_skips: Boolean(data.allowSkips),
      expected_effect: data.expectedEffect,
      identity_decision: data.identityDecision,
      identity_decision_ref: data.identityDecisionRef,
    },
  }),

  // ========== 本体关系 CRUD ==========
  previewRelationshipEdit: (projectId, ontologyId, data) => request({
    url: `/v1/ontology/${ontologyId}/relationship-edit-preview`, method: 'POST', params: { project_id: projectId }, data, silentError: true,
  }),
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

  validateRelation: (projectId, ontologyId, relId, checkScope = 'sample') => request({
    url: `/v1/ontology/${ontologyId}/relations/${encodeURIComponent(relId)}/validate`,
    method: 'POST', params: { project_id: projectId, check_scope: checkScope }, silentError: true,
  }),
  getRelationValidation: (projectId, ontologyId, relId, checkScope = 'sample') => request({
    url: `/v1/ontology/${ontologyId}/relations/${encodeURIComponent(relId)}/validate`,
    method: 'GET', params: { project_id: projectId, check_scope: checkScope }, cacheTtlMs: 0, silentError: true,
  }),
  retryRelationValidation: (projectId, ontologyId, relId, checkScope = 'sample') => request({
    url: `/v1/ontology/${ontologyId}/relations/${encodeURIComponent(relId)}/validate/retry`,
    method: 'POST', params: { project_id: projectId, check_scope: checkScope }, silentError: true,
  }),

  deleteRelation: (projectId, ontologyId, relId) => request({
    url: `/v1/ontology/${ontologyId}/relations/${relId}`,
    method: 'DELETE',
    params: { project_id: projectId }
  }),

  // ========== 本体属性 CRUD ==========
  previewAttributeKeyedLookup: (projectId, ontologyId, data) => request({
    url: `/v1/ontology/${ontologyId}/attribute-keyed-lookup/preview`,
    method: 'POST',
    params: { project_id: projectId },
    data,
    silentError: true,
  }),

  applyAttributeKeyedLookup: (projectId, ontologyId, data) => request({
    url: `/v1/ontology/${ontologyId}/attribute-keyed-lookup/apply`,
    method: 'POST',
    params: { project_id: projectId },
    data,
    silentError: true,
  }),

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

  // ========== 本体对象 Action / Function CRUD ==========
  listActions: (projectId, ontologyId, className) => request({
    url: `/v1/ontology/${ontologyId}/classes/${encodeURIComponent(className)}/actions`,
    method: 'GET',
    params: { project_id: projectId },
  }),

  createAction: (projectId, ontologyId, className, data) => request({
    url: `/v1/ontology/${ontologyId}/classes/${encodeURIComponent(className)}/actions`,
    method: 'POST',
    params: { project_id: projectId },
    data,
  }),

  updateAction: (projectId, ontologyId, className, actionKey, data) => request({
    url: `/v1/ontology/${ontologyId}/classes/${encodeURIComponent(className)}/actions/${encodeURIComponent(actionKey)}`,
    method: 'PUT',
    params: { project_id: projectId },
    data,
  }),

  deleteAction: (projectId, ontologyId, className, actionKey) => request({
    url: `/v1/ontology/${ontologyId}/classes/${encodeURIComponent(className)}/actions/${encodeURIComponent(actionKey)}`,
    method: 'DELETE',
    params: { project_id: projectId },
  }),

  listFunctions: (projectId, ontologyId, className) => request({
    url: `/v1/ontology/${ontologyId}/classes/${encodeURIComponent(className)}/functions`,
    method: 'GET',
    params: { project_id: projectId },
  }),

  createFunction: (projectId, ontologyId, className, data) => request({
    url: `/v1/ontology/${ontologyId}/classes/${encodeURIComponent(className)}/functions`,
    method: 'POST',
    params: { project_id: projectId },
    data,
  }),

  updateFunction: (projectId, ontologyId, className, functionKey, data) => request({
    url: `/v1/ontology/${ontologyId}/classes/${encodeURIComponent(className)}/functions/${encodeURIComponent(functionKey)}`,
    method: 'PUT',
    params: { project_id: projectId },
    data,
  }),

  deleteFunction: (projectId, ontologyId, className, functionKey) => request({
    url: `/v1/ontology/${ontologyId}/classes/${encodeURIComponent(className)}/functions/${encodeURIComponent(functionKey)}`,
    method: 'DELETE',
    params: { project_id: projectId },
  }),

  generateCapabilityDraft: (projectId, ontologyId, className, data) => request({
    url: `/v1/ontology/${ontologyId}/classes/${encodeURIComponent(className)}/capability-drafts`,
    method: 'POST',
    params: { project_id: projectId },
    data,
  }),

  getCapabilityDraftGenerationJob: (projectId, ontologyId, className, jobId) => request({
    url: `/v1/ontology/${ontologyId}/classes/${encodeURIComponent(className)}/capability-drafts/${encodeURIComponent(jobId)}`,
    method: 'GET',
    params: { project_id: projectId },
  }),

  listFunctionVersions: (projectId, ontologyId, className, functionKey) => request({
    url: `/v1/ontology/${ontologyId}/classes/${encodeURIComponent(className)}/functions/${encodeURIComponent(functionKey)}/versions`,
    method: 'GET',
    params: { project_id: projectId },
  }),

  getFunctionVersion: (projectId, ontologyId, className, functionKey, versionId) => request({
    url: `/v1/ontology/${ontologyId}/classes/${encodeURIComponent(className)}/functions/${encodeURIComponent(functionKey)}/versions/${encodeURIComponent(versionId)}`,
    method: 'GET',
    params: { project_id: projectId },
  }),

  createFunctionVersion: (projectId, ontologyId, className, functionKey, data) => request({
    url: `/v1/ontology/${ontologyId}/classes/${encodeURIComponent(className)}/functions/${encodeURIComponent(functionKey)}/versions`,
    method: 'POST',
    params: { project_id: projectId },
    data,
  }),

  generateFunctionCode: (projectId, ontologyId, className, functionKey, data) => request({
    url: `/v1/ontology/${ontologyId}/classes/${encodeURIComponent(className)}/functions/${encodeURIComponent(functionKey)}/code-generation`,
    method: 'POST',
    params: { project_id: projectId },
    data,
  }),

  getFunctionCodeGenerationJob: (projectId, ontologyId, className, functionKey, jobId) => request({
    url: `/v1/ontology/${ontologyId}/classes/${encodeURIComponent(className)}/functions/${encodeURIComponent(functionKey)}/code-generation/${encodeURIComponent(jobId)}`,
    method: 'GET',
    params: { project_id: projectId },
  }),

  getFunctionRuntimeProfile: (projectId, ontologyId, className, functionKey) => request({
    url: `/v1/ontology/${ontologyId}/classes/${encodeURIComponent(className)}/functions/${encodeURIComponent(functionKey)}/runtime-profile`,
    method: 'GET',
    params: { project_id: projectId },
  }),

  validateFunctionVersion: (projectId, ontologyId, className, functionKey, versionId, data = {}) => request({
    url: `/v1/ontology/${ontologyId}/classes/${encodeURIComponent(className)}/functions/${encodeURIComponent(functionKey)}/versions/${encodeURIComponent(versionId)}/validate`,
    method: 'POST',
    params: { project_id: projectId },
    data,
  }),

  publishFunctionVersion: (projectId, ontologyId, className, functionKey, versionId) => request({
    url: `/v1/ontology/${ontologyId}/classes/${encodeURIComponent(className)}/functions/${encodeURIComponent(functionKey)}/versions/${encodeURIComponent(versionId)}/publish`,
    method: 'POST',
    params: { project_id: projectId },
  }),

  restoreFunctionVersion: (projectId, ontologyId, className, functionKey, versionId) => request({
    url: `/v1/ontology/${ontologyId}/classes/${encodeURIComponent(className)}/functions/${encodeURIComponent(functionKey)}/versions/${encodeURIComponent(versionId)}/restore`,
    method: 'POST',
    params: { project_id: projectId },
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

  // 属性「数据类型」下拉的三态选项（2026-10-11）：直接可映射 / 需显式转换（附样本验证过的格式）/ 阻断
  fetchAttributeTypeOptions: (projectId, ontologyId, attributeId) => request({
    url: `/v1/ontology/${ontologyId}/attributes/${attributeId}/type-options`,
    method: 'GET',
    params: { project_id: projectId },
  }),


  // 类型冲突的第二条出路：按样本全量验证的显式转换建议（apply=true 时落盘并重编译规则）
  mappingTransformAdvice: (projectId, ontologyId, data = {}) => request({
    url: `/v1/ontology/${ontologyId}/mapping-transform-advice`,
    method: 'POST',
    params: { project_id: projectId },
    data,
  }),

  generateDataPreview: (projectId, ontologyId, data = {}) => request({
    url: `/v1/ontology/${ontologyId}/data-preview`,
    method: 'POST',
    projectId,
    params: { project_id: projectId },
    data: { page: 1, page_size: 20, force_refresh: false, ...data },
    // First-run previews may execute several LLM structuring rules; keep this
    // request longer than the interactive default while snapshot reuse stays fast.
    timeout: 300000,
  }),

  saveMappingDefinitions: (projectId, ontologyId, data) => request({
    url: `/v1/ontology/${ontologyId}/mapping-definitions`,
    method: 'PUT',
    params: { project_id: projectId },
    data
  }),

  // 2026-11-07：删除一条字段映射（只删映射事实，同事务 retire 对应可执行规则版本并写审计）。
  // 与 Harness 工具 write_ontology(action=field_mappings, payload.remove_mapping_keys=[...]) 同一实现。
  deleteMappingDefinition: (projectId, ontologyId, mappingId, options = {}) => request({
    url: `/v1/ontology/${ontologyId}/mapping-definitions/${encodeURIComponent(mappingId)}`,
    method: 'DELETE',
    params: { project_id: projectId, reason: options.reason || undefined }
  }),

  previewCompoundMapping: (projectId, ontologyId, mappingId, data) => request({
    url: `/v1/ontology/${ontologyId}/mapping-definitions/${encodeURIComponent(mappingId)}/compound-preview`,
    method: 'POST', params: { project_id: projectId }, data
  }),

  validateMappingRuleCanvas: (projectId, ontologyId, mappingId, data) => request({
    url: `/v1/ontology/${ontologyId}/mapping-definitions/${encodeURIComponent(mappingId)}/rule-canvas/validate`,
    method: 'POST',
    params: { project_id: projectId },
    data
  }),

  readMappingTrial: (projectId, ontologyId, mappingId, runId) => request({
    url: `/v1/ontology/${ontologyId}/mapping-definitions/${encodeURIComponent(mappingId)}/rule-canvas/trial-results`,
    method: 'GET', params: { project_id: projectId, run_id: runId || undefined }
  }),

  compareMappingTrial: (projectId, ontologyId, mappingId, runId) => request({
    url: `/v1/ontology/${ontologyId}/mapping-definitions/${encodeURIComponent(mappingId)}/rule-canvas/trial-comparison`,
    method: 'POST', params: { project_id: projectId, run_id: runId }
  }),

  migrateMappingDefinitions: (projectId, ontologyId) => request({
    url: `/v1/ontology/${ontologyId}/mapping-definitions/migrate`,
    method: 'POST',
    params: { project_id: projectId }
  }),

  // ========== 映射规则确定性生成（弹框入口，不经过 Harness） ==========
  getMappingRulesGenerationPlan: (projectId, ontologyId) => request({
    url: `/v1/ontology/${ontologyId}/mapping-rules/generation-plan`,
    method: 'GET',
    params: { project_id: projectId }
  }),

  batchCompileMappingRules: (projectId, ontologyId, data = {}) => request({
    url: `/v1/ontology/${ontologyId}/mapping-rules/batch-compile`,
    method: 'POST',
    params: { project_id: projectId },
    data: { generation_scope: 'ontology', needs_rule_generation_only: true, ...data }
  }),

  // 手动建模工作台的「本体优先底稿」：打开工作台时先铺当前本体现状（只读）。
  // 需要按数据来源铺字段时再调下面的 direct-mapping-proposal 并进同一份底稿。
  getManualModelingDraft: (projectId, data = {}) => request({
    url: '/v1/ontology/manual-modeling-draft',
    method: 'POST',
    data: {
      project_id: projectId,
      ontology_id: Number(data.ontologyId || 0),
      datasource_id: Number(data.datasourceId || 0),
    },
  }),

  // 关系「数据生成规则」写入前校验（连接条件 / 来源引用 / 谓词），不要求关系已落库。
  validateRelationshipRule: (projectId, datasourceId, data = {}) => request({
    url: '/v1/ontology/relationship-rule/validate',
    method: 'POST',
    data: {
      project_id: projectId,
      datasource_id: datasourceId,
      relationship: data.relationship || data,
    },
  }),

  // 关系「连接字段」的确定性推荐（2026-10-10）：只读项目内已核验来源事实 + Schema，
  // 唯一实现在后端 draft_semantic_only_materialization_rule；这里只做透传。
  draftRelationshipRule: (data = {}) => request({
    url: '/v1/ontology/relationship-rule/draft',
    method: 'POST',
    data,
  }),

  // 1:1 直映建模（零 LLM 确定性）：提案生成 + 确认写入
  // 传 ontologyId 时提案会读取本体里已有的对象，同源对象标 existing=true（复用它而不是重建）。
  getDirectMappingProposal: (projectId, datasourceId, data = {}) => request({
    url: '/v1/ontology/direct-mapping-proposal',
    method: 'POST',
    data: {
      project_id: projectId,
      datasource_id: datasourceId,
      ontology_id: Number(data.ontologyId || 0),
      include_expected_match: data.includeExpectedMatch !== false,
    },
  }),

  // 只读计算一组关系端点的「预期关联度」（受控样本命中率）
  getDirectMappingExpectedMatch: (projectId, datasourceId, relationships = []) => request({
    url: '/v1/ontology/direct-mapping-expected-match',
    method: 'POST',
    data: {
      project_id: projectId,
      datasource_id: datasourceId,
      relationships,
    },
  }),

  commitDirectMapping: (projectId, datasourceId, data = {}) => sendIdentityEdit({
    url: '/v1/ontology/direct-mapping-commit',
    method: 'POST',
    data: {
      project_id: projectId,
      datasource_id: datasourceId,
      entities: data.entities || [],
      relationships: data.relationships || [],
      domains: data.domains || [],
      // 提案读取时带回的建模范围哈希，写入侧范围门禁要求原样返回
      scope_hash: data.scopeHash || '',
    },
  }),

  // 资源树「一键映射为本体对象」：表粒度直映，支持跨数据来源多选（用户 2026-09-29）
  // selections: [{ datasource_id, table_names: [...] }]
  // preview 只读，返回将新建/复用的对象、关系与被跳过的表（建模范围外 / 缺字段说明）；
  // commit 逐数据来源确定性写入，失败源不影响已写入的源（data.results[] 逐源汇报）。
  previewTableMapping: (projectId, selections = [], data = {}) => request({
    url: '/v1/ontology/table-mapping-preview',
    method: 'POST',
    data: {
      project_id: projectId,
      ontology_id: Number(data.ontologyId || 0),
      selections,
    },
  }),

  commitTableMapping: (projectId, selections = [], data = {}) => request({
    url: '/v1/ontology/table-mapping-commit',
    method: 'POST',
    data: {
      project_id: projectId,
      ontology_id: Number(data.ontologyId || 0),
      selections,
    },
  }),

  // 手动建模画布（用户 2026-09-29）：画布裁决的只读预览 / 确定性写入 / AI 建议标记。
  // 与「一键直映」共用同一套落库链路，差别只有：对象带 materialize_source_fields=false，
  // 只写用户拖进桶里的字段（支持一表拆多对象、多表并一对象）。
  //
  // ⚠️ `human_confirmed`（2026-10-10 走查实测补上）：后端 `manual_modeling_canvas.py::_build_plan`
  // 只在它为 true 时给"本次真正新建"的对象补 `object_decisions`；不传 ⇒ ≥3 个"一表一对象"的批次
  // 必然被写门禁拦（`missing_object_boundary_decisions`，提交返回 code 400）。
  // 画布本来就是"人在画布上确认边界"的路径，所以这条恒为真——**之前全仓没有一处发过这个字段，
  // 等于后端那条能力是死代码，画布主路径根本走不通**。
  previewManualCanvas: (projectId, data = {}) => request({
    url: '/v1/ontology/manual-canvas-preview',
    method: 'POST',
    /**
     * ⚠️ `silentBusinessError`（2026-10-13 修）：后端"没有可写入的对象"返回的是
     * `{code:400, message:'没有可写入的对象：请把表或字段拖进右侧的对象桶后再确认'}`。
     * 不关拦截器提示 ⇒ 拦截器弹一遍后端原文，画布 `runPrecheck` 的 catch 又弹一遍「预检失败」，
     * **同一次失败两条通知**（用户打开「待你拍板」就吃到）。
     * 口径与 `commitManualCanvas` / `manualCanvasAdvice` 一致：失败提示由画布自己按人话给。
     */
    silentBusinessError: true,
    data: {
      project_id: projectId,
      ontology_id: Number(data.ontologyId || 0),
      objects: data.objects || [],
      domains: data.domains || [],
      relationships: data.relationships || [],
      include_relationships: data.include_relationships !== false,
      scope_hash: data.scopeHash || '',
      human_confirmed: data.humanConfirmed !== false,
      ...(data.remapping ? {
        remapping: data.remapping, expected_effect: data.expectedEffect,
        identity_decision: data.identityDecision, identity_decision_ref: data.identityDecisionRef,
      } : {}),
    },
  }),

  /**
   * 画布 AI 建议（后端 `POST /v1/ontology/manual-canvas-advice`，契约 `CanvasAdviceRequest`）。
   * ⚠️ 2026-10-10 补回：这个封装与画布里的 `loadAdvice()` **一度同时消失**（只留下 3 处调用），
   * 导致打开画布即抛 `loadAdvice is not defined`、"AI 建议"整块失效。
   */
  manualCanvasAdvice: (projectId, data = {}) => request({
    url: '/v1/ontology/manual-canvas-advice',
    method: 'POST',
    // 失败提示由画布自己按"人话 + 去处"给（与 commit 同一口径），别让拦截器再弹一条
    silentBusinessError: true,
    data: { project_id: projectId, ...data },
  }),
  commitManualCanvas: (projectId, data = {}) => sendIdentityEdit({
    url: '/v1/ontology/manual-canvas-commit',
    method: 'POST',
    // 失败提示由画布自己按"人话 + 去处"给（写门禁的原文是后端术语），
    // 关掉拦截器的通用提示，避免同一件事连弹两条。
    silentBusinessError: true,
    data: {
      project_id: projectId,
      ontology_id: Number(data.ontologyId || 0),
      objects: data.objects || [],
      domains: data.domains || [],
      relationships: data.relationships || [],
      include_relationships: data.include_relationships !== false,
      scope_hash: data.scopeHash || '',
      human_confirmed: data.humanConfirmed !== false,
      ...(data.remapping ? {
        remapping: data.remapping, expected_effect: data.expectedEffect,
        identity_decision: data.identityDecision, identity_decision_ref: data.identityDecisionRef,
      } : {}),
    },
  }),

  // 画布 AI 建议（拆分 / 合并 / 忽略 / 对象候选）：受控专用生成任务，不走 Harness。
  // generate=false 只读缓存；force=true 强制重新生成。
  getManualCanvasAdvice: (projectId, data = {}) => request({
    url: '/v1/ontology/manual-canvas-advice',
    method: 'POST',
    data: {
      project_id: projectId,
      datasource_ids: (data.datasourceIds || []).map(Number).filter(Boolean),
      force: Boolean(data.force),
      generate: data.generate !== false,
    },
  }),

}

// ========== 安全与合规策略（三员管理 / 等保，用户 2026-09-30）==========
// 全部开关默认关闭；GET 需 system.setting.manage，PUT 需 security.policy.manage（安全管理员）。
export const securityPolicy = {
  get: () => request({
    url: '/v1/security/policy',
    method: 'GET',
    silentError: true,
  }),

  update: (data) => request({
    url: '/v1/security/policy',
    method: 'PUT',
    data,
  }),
}

// ========== AI Runtime API ==========
export const aiRuntime = {
  getRuntimePolicy: () => request({
    url: '/v1/llm-configs/runtime-policy',
    method: 'GET',
    silentError: true,
  }),

  updateRuntimePolicy: (data) => request({
    url: '/v1/llm-configs/runtime-policy',
    method: 'PUT',
    data,
  }),

  /** 模型档案候选池（同场景可多条：生效的那条 + 候选）。 */
  listLlmConfigs: (params = {}) => request({
    url: '/v1/llm-configs',
    method: 'GET',
    params,
    silentError: true,
  }),

  /** 把某条档案设为该场景的平台默认。 */
  setDefaultLlmConfig: (configId) => request({
    url: `/v1/llm-configs/set-default/${configId}`,
    method: 'POST',
  }),

  /** 模型连接（API 端点 + 密钥）：同一端点下的多个模型共用一条连接。 */
  /** 用户 2026-09-30：拉取某供应商支持的模型 ID 列表（OpenAI 兼容 GET /v1/models；拉不到返回 models: []）。 */
  listLlmProviderModels: (data) => request({
    url: '/v1/llm-providers/models',
    method: 'POST',
    data,
    silentError: true,
  }),

  listLlmProviders: () => request({
    url: '/v1/llm-providers',
    method: 'GET',
    silentError: true,
  }),

  createLlmProvider: (data) => request({
    url: '/v1/llm-providers',
    method: 'POST',
    data,
  }),

  updateLlmProvider: (providerId, data) => request({
    url: `/v1/llm-providers/${providerId}`,
    method: 'PUT',
    data,
  }),

  deleteLlmProvider: (providerId) => request({
    url: `/v1/llm-providers/${providerId}`,
    method: 'DELETE',
  }),

  /** 会话级模型绑定现状 + 可切换候选（AI 对话框底部模型入口的数据来源）。 */
  getConversationModel: (conversationId) => request({
    url: `/v1/ai/conversations/${encodeURIComponent(conversationId)}/model`,
    method: 'GET',
    silentError: true,
  }),

  /** 切换该会话使用的模型（下一轮生效）；传 null 表示恢复跟随默认。 */
  setConversationModel: (conversationId, data) => request({
    url: `/v1/ai/conversations/${encodeURIComponent(conversationId)}/model`,
    method: 'PUT',
    data,
  }),

  /**
   * 当前登录用户自己的默认模型（2026-10-08 P1：多网关场景下每个用户默认走自己那套）。
   * 解析链：会话绑定 → 用户默认 → 平台默认；会话未绑定时才轮到它。
   */
  getModelPreference: () => request({
    url: '/v1/ai/model-preference',
    method: 'GET',
    silentError: true,
  }),

  /** 设置/清空当前用户自己的默认模型；`model_config_id` 传 null 表示清空。 */
  setModelPreference: (data) => request({
    url: '/v1/ai/model-preference',
    method: 'PUT',
    data,
  }),

  getRuntimeDiagnosticsPreflight: () => request({
    url: '/v1/ai/runtime-diagnostics/preflight',
    method: 'GET',
    silentError: true,
  }),

  startRuntimeDiagnosticsProbe: (projectId = 0) => request({
    url: '/v1/ai/runtime-diagnostics/probe',
    method: 'POST',
    data: { project_id: projectId || 0 },
    silentError: true,
  }),

  getRuntimeDiagnosticsProbe: (taskId) => request({
    url: `/v1/ai/runtime-diagnostics/probe/${encodeURIComponent(taskId)}`,
    method: 'GET',
    silentError: true,
  }),

  listConversations: (params = {}) => request({
    url: '/v1/ai/conversations',
    method: 'GET',
    params,
    silentError: true,
  }),

  /**
   * 用户 2026-09-30：**没有选择项目时不能把 `project_id: 0` 发出去**。
   * 后端 `NotFoundException("Project", 0)` 的文案是 `f"{resource} not found"`（0 是 falsy，不带 id）
   * → 前端就会看到「Project not found」，在 AI 对话框里随便打一个字都会弹。
   * 后端 `create_conversation` 本就允许 `project_id` 为空（`if request.project_id is not None` 才校验项目权限），
   * 所以这里在**接口层**统一把 0/空值剥掉，一处覆盖所有调用点（会话创建 / 发送消息都走它）。
   */
  createConversation: (data = {}) => {
    const { project_id: rawProjectId, ...rest } = data || {}
    const projectId = Number(rawProjectId)
    const payload = Number.isFinite(projectId) && projectId > 0 ? { project_id: projectId, ...rest } : rest
    return request({
      url: '/v1/ai/conversations',
      method: 'POST',
      data: payload,
    })
  },

  suggestNpcBubbles: (data) => request({
    url: '/v1/ai/conversations/npc-suggestions',
    method: 'POST',
    data,
    silentError: true,
  }),

  searchContextResources: (data) => request({
    url: '/v1/ai/conversations/context-resources/search',
    method: 'POST',
    data,
    silentError: true,
  }),

  getConversation: (conversationId) => request({
    url: `/v1/ai/conversations/${conversationId}`,
    method: 'GET',
    silentError: true,
  }),

  replayEvents: (conversationId, params = {}) => request({
    url: `/v1/ai/conversations/${conversationId}/events`,
    method: 'GET',
    params,
    silentError: true,
  }),

  getAgentState: (conversationId) => request({
    url: `/v1/ai/conversations/${conversationId}/agent-state`,
    method: 'GET',
    silentError: true,
  }),

  // 会话级 Token 用量与上下文占用（AI 对话框底部统计条）：口径见后端
  // services/ai_runtime/conversation_usage.py，与执行链弹框同源。
  getConversationUsageStats: (conversationId) => request({
    url: `/v1/ai/conversations/${conversationId}/usage-stats`,
    method: 'GET',
    silentError: true,
  }),

  updateConversation: (conversationId, data) => request({
    url: `/v1/ai/conversations/${conversationId}`,
    method: 'PATCH',
    data,
  }),

  deleteConversation: (conversationId) => request({
    url: `/v1/ai/conversations/${conversationId}`,
    method: 'DELETE',
  }),

  addMessage: (conversationId, data) => request({
    url: `/v1/ai/conversations/${conversationId}/messages`,
    method: 'POST',
    data,
  }),

  retryModelRequest: (conversationId, messageId) => request({
    url: `/v1/ai/conversations/${conversationId}/messages/${encodeURIComponent(messageId)}/model-request/retry`,
    method: 'POST',
  }),

  persistPartialMessage: (conversationId, data) => request({
    url: `/v1/ai/conversations/${conversationId}/messages/partial`,
    method: 'POST',
    data,
  }),

  stopStream: (conversationId, data) => request({
    url: `/v1/ai/conversations/${conversationId}/stream/stop`,
    method: 'POST',
    data,
  }),

  resumeConversation: (conversationId, data) => request({
    url: `/v1/ai/conversations/${conversationId}/resume`,
    method: 'POST',
    data,
  }),

  getConversationGoal: (conversationId) => request({
    url: `/v1/ai/conversations/${conversationId}/goal`,
    method: 'GET',
    silentError: true,
  }),

  createConversationGoal: (conversationId, data) => request({
    url: `/v1/ai/conversations/${conversationId}/goal`,
    method: 'POST',
    data,
  }),

  updateConversationGoal: (conversationId, data) => request({
    url: `/v1/ai/conversations/${conversationId}/goal`,
    method: 'PATCH',
    data,
  }),

  clearConversationGoal: (conversationId) => request({
    url: `/v1/ai/conversations/${conversationId}/goal`,
    method: 'DELETE',
  }),

  listConversationQueue: (conversationId) => request({
    url: `/v1/ai/conversations/${conversationId}/queue`,
    method: 'GET',
    silentError: true,
  }),

  enqueueConversationItem: (conversationId, data) => request({
    url: `/v1/ai/conversations/${conversationId}/queue`,
    method: 'POST',
    data,
  }),

  updateQueueItem: (conversationId, queueItemId, data) => request({
    url: `/v1/ai/conversations/${conversationId}/queue/${encodeURIComponent(queueItemId)}`,
    method: 'PATCH',
    data,
  }),

  removeQueueItem: (conversationId, queueItemId) => request({
    url: `/v1/ai/conversations/${conversationId}/queue/${encodeURIComponent(queueItemId)}`,
    method: 'DELETE',
  }),

  steerQueueItem: (conversationId, queueItemId) => request({
    url: `/v1/ai/conversations/${conversationId}/queue/${encodeURIComponent(queueItemId)}/steer`,
    method: 'POST',
  }),

  addAttachment: (conversationId, data) => request({
    url: `/v1/ai/conversations/${conversationId}/attachments`,
    method: 'POST',
    data,
  }),

  uploadAttachment: (conversationId, formData, params = {}) => request({
    url: `/v1/ai/conversations/${conversationId}/attachments/upload`,
    method: 'POST',
    data: formData,
    // 附件走单次请求（不分片），默认 30s 传不完几十 MB；上传时间随文件大小与上行带宽增长。
    timeout: 600000,
    params: {
      project_id: params.project_id || null,
      visibility: params.visibility || 'private',
      domain: params.domain || null,
      is_included_in_context: params.is_included_in_context !== undefined ? params.is_included_in_context : true,
      sensitivity_level: params.sensitivity_level || 'low',
      summary: params.summary || null,
      source_message_id: params.source_message_id || null,
    },
    onUploadProgress: params.onUploadProgress,
  }),

  uploadAttachmentsBatch: (conversationId, formData, params = {}) => request({
    url: `/v1/ai/conversations/${conversationId}/attachments/batch-upload`,
    method: 'POST',
    data: formData,
    // 批量附件同样是单次 multipart 请求；逐批小文件也可能因为总量大而超过默认 30s。
    timeout: 600000,
    params: {
      project_id: params.project_id || null,
      visibility: params.visibility || 'private',
      domain: params.domain || null,
      is_included_in_context: params.is_included_in_context !== undefined ? params.is_included_in_context : true,
      sensitivity_level: params.sensitivity_level || 'low',
      summary: params.summary || null,
      source_message_id: params.source_message_id || null,
    },
    onUploadProgress: params.onUploadProgress,
  }),

  addContextItem: (conversationId, data) => request({
    url: `/v1/ai/conversations/${conversationId}/context-items`,
    method: 'POST',
    data,
  }),

  upsertPageContext: (conversationId, data) => request({
    url: `/v1/ai/conversations/${conversationId}/page-context`,
    method: 'POST',
    data,
  }),

  branchConversation: (conversationId, data) => request({
    url: `/v1/ai/conversations/${conversationId}/branch`,
    method: 'POST',
    data,
  }),

  getContextSummary: (conversationId) => request({
    url: `/v1/ai/conversations/${conversationId}/context-summary`,
    method: 'GET',
  }),

  getAuthorizationEnvelope: (projectId) => request({
    url: '/v1/ai/conversations/authorization-envelope/current',
    method: 'GET',
    params: projectId ? { project_id: projectId } : {},
    silentError: true,
  }),

  // 跨模块状态共享：查询 AI 执行结果
  listModuleResults: (params = {}) => request({
    url: '/v1/ai/conversations/module-results',
    method: 'GET',
    params,
    silentError: true,
  }),

  getLatestModuleResult: (params = {}) => request({
    url: '/v1/ai/conversations/module-results/latest',
    method: 'GET',
    params,
    silentError: true,
  }),
}

// ========== AI Execution Chain API ==========
export const aiExecutionChain = {
  list: (projectId, params = {}) => request({
    url: '/v1/ai/execution-chains',
    method: 'GET',
    params: { project_id: projectId, ...params },
    silentError: true,
  }),

  getExecutionChain: (rootTraceId, projectId) => request({
    url: `/v1/ai/execution-chains/${encodeURIComponent(rootTraceId)}`,
    method: 'GET',
    params: { project_id: projectId },
    timeout: 120000,
    silentError: true,
  }),

  getExecutionSpan: (rootTraceId, spanId, projectId) => request({
    url: `/v1/ai/execution-chains/${encodeURIComponent(rootTraceId)}/spans/${encodeURIComponent(spanId)}`,
    method: 'GET',
    params: { project_id: projectId },
    silentError: true,
  }),

  downloadExecutionArtifact: (rootTraceId, artifactId, projectId) => request({
    url: `/v1/ai/execution-chains/${encodeURIComponent(rootTraceId)}/artifacts/${encodeURIComponent(artifactId)}`,
    method: 'GET',
    params: { project_id: projectId },
    responseType: 'blob',
    silentError: true,
  }),

  exportExecutionChain: (rootTraceId, projectId) => request({
    url: `/v1/ai/execution-chains/${encodeURIComponent(rootTraceId)}/export`,
    method: 'GET',
    params: { project_id: projectId },
    silentError: true,
  }),
}

// ========== AI Monitoring Center API ==========
export const aiMonitoring = {
  getExecutors: () => request({ url: '/v1/ai-monitoring/executors', method: 'GET', silentError: true }),
  getRuntime: () => request({ url: '/v1/ai-monitoring/runtime', method: 'GET', silentError: true }),
  setRuntime: (enabled) => request({ url: '/v1/ai-monitoring/runtime', method: 'PUT', data: { enabled }, silentError: true }),
  getSummary: (params = {}) => request({ url: '/v1/ai-monitoring/summary', method: 'GET', params, silentError: true }),
  getTrend: (params = {}) => request({ url: '/v1/ai-monitoring/trend', method: 'GET', params, silentError: true }),
  getBreakdown: (params = {}) => request({ url: '/v1/ai-monitoring/breakdown', method: 'GET', params, silentError: true }),
  listProjects: (params = {}) => request({ url: '/v1/ai-monitoring/projects', method: 'GET', params, silentError: true }),
  listModels: (params = {}) => request({ url: '/v1/ai-monitoring/models', method: 'GET', params, silentError: true }),
  listTraces: (params = {}) => request({ url: '/v1/ai-monitoring/traces', method: 'GET', params, silentError: true }),
  getHealth: (params = {}) => request({ url: '/v1/ai-monitoring/health', method: 'GET', params, silentError: true }),
}

export const aiQuickTasks = {
  getFieldModelingAdvice: (params) => request({
    url: '/v1/ai/quick-tasks/field/modeling-advice',
    method: 'GET',
    params,
    silentError: true,
  }),

  generateFieldModelingAdvice: (data) => request({
    url: '/v1/ai/quick-tasks/field/modeling-advice',
    method: 'POST',
    data,
    silentError: true,
  }),

  suggestOntologyRelationshipName: (data) => request({
    url: '/v1/ai/quick-tasks/ontology/relationship-name',
    method: 'POST',
    timeout: 90000,
    silentError: true,
    data,
  }),

  suggestOntologyObjectName: (data) => request({
    url: '/v1/ai/quick-tasks/ontology/object-name',
    method: 'POST',
    data,
  }),

  /**
   * 主键（身份规则）**兜底**推荐：只在确定性推荐拿不到时才用（画布「未定主键」的 AI 兜底入口）。
   * 走专用 quick task，不是 Harness 会话：输入=对象+字段画像，输出=主键候选，契约固定单次生成。
   */
  suggestOntologyIdentityRule: (data) => request({
    url: '/v1/ai/quick-tasks/ontology/identity-rule',
    method: 'POST',
    data,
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

// ========== Notifications API ==========
export const notifications = {
  detail: (id) => request({ url: `/v1/notifications/${encodeURIComponent(id)}`, method: 'GET' }),
  listCenterItems: (params) => request({
    url: '/v1/notification-center/items',
    method: 'GET',
    params,
    // 迁移任务完成后附件会异步写入通知；消息中心必须读取最新附件元数据。
    noCache: true,
  }),

  list: (params) => request({ url: '/v1/notifications', method: 'GET', params }),

  markAsRead: (notificationId) => request({ url: `/v1/notifications/${notificationId}/read`, method: 'POST' }),

  markAllAsRead: () => request({ url: '/v1/notifications/mark-all-read', method: 'POST' }),

  getUnreadCount: () => request({ url: '/v1/notifications/unread-count', method: 'GET' }),

  getStatistics: () => request({ url: '/v1/notifications/statistics', method: 'GET' }),

  getPreferences: () => request({ url: '/v1/notifications/preferences', method: 'GET' }),

  updatePreferences: (data) => request({ url: '/v1/notifications/preferences', method: 'PUT', data }),

  downloadAttachment: (notificationId) => request({
    url: `/v1/notifications/${notificationId}/download`,
    method: 'GET',
    responseType: 'blob',
    timeout: 300000,
  }),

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

const scheduledTaskContext = (projectId, params = {}) => ({
  projectId: Number(projectId),
  params: { project_id: Number(projectId), ...params },
})

// ========== Project Scheduled AI Tasks ==========
export const scheduledTasks = {
  listTemplates: (projectId) => request({
    url: `/v1/projects/${projectId}/scheduled-tasks/templates`,
    method: 'GET',
    ...scheduledTaskContext(projectId),
  }),
  previewSchedule: (projectId, data) => request({
    url: `/v1/projects/${projectId}/scheduled-tasks/schedule-preview`,
    method: 'POST', data,
    ...scheduledTaskContext(projectId),
  }),
  list: (projectId, params = {}) => request({
    url: `/v1/projects/${projectId}/scheduled-tasks`,
    method: 'GET',
    ...scheduledTaskContext(projectId, params),
  }),
  create: (projectId, data) => request({
    url: `/v1/projects/${projectId}/scheduled-tasks`,
    method: 'POST', data,
    ...scheduledTaskContext(projectId),
  }),
  get: (projectId, planId) => request({
    url: `/v1/projects/${projectId}/scheduled-tasks/${encodeURIComponent(planId)}`,
    method: 'GET',
    ...scheduledTaskContext(projectId),
  }),
  update: (projectId, planId, data) => request({
    url: `/v1/projects/${projectId}/scheduled-tasks/${encodeURIComponent(planId)}`,
    method: 'PATCH', data,
    ...scheduledTaskContext(projectId),
  }),
  delete: (projectId, planId) => request({
    url: `/v1/projects/${projectId}/scheduled-tasks/${encodeURIComponent(planId)}`,
    method: 'DELETE',
    ...scheduledTaskContext(projectId),
  }),
  pause: (projectId, planId) => request({
    url: `/v1/projects/${projectId}/scheduled-tasks/${encodeURIComponent(planId)}/pause`,
    method: 'POST',
    ...scheduledTaskContext(projectId),
  }),
  resume: (projectId, planId) => request({
    url: `/v1/projects/${projectId}/scheduled-tasks/${encodeURIComponent(planId)}/resume`,
    method: 'POST',
    ...scheduledTaskContext(projectId),
  }),
  validate: (projectId, planId) => request({
    url: `/v1/projects/${projectId}/scheduled-tasks/${encodeURIComponent(planId)}/validate`,
    method: 'POST',
    ...scheduledTaskContext(projectId),
  }),
  runNow: (projectId, planId, data = {}) => request({
    url: `/v1/projects/${projectId}/scheduled-tasks/${encodeURIComponent(planId)}/run-now`,
    method: 'POST', data,
    ...scheduledTaskContext(projectId),
  }),
  listRuns: (projectId, planId, params = {}) => request({
    url: `/v1/projects/${projectId}/scheduled-tasks/${encodeURIComponent(planId)}/runs`,
    method: 'GET',
    ...scheduledTaskContext(projectId, params),
  }),
  getRun: (projectId, planId, runId) => request({
    url: `/v1/projects/${projectId}/scheduled-tasks/${encodeURIComponent(planId)}/runs/${encodeURIComponent(runId)}`,
    method: 'GET',
    ...scheduledTaskContext(projectId),
  }),
  cancelRun: (projectId, planId, runId, data = {}) => request({
    url: `/v1/projects/${projectId}/scheduled-tasks/${encodeURIComponent(planId)}/runs/${encodeURIComponent(runId)}/cancel`,
    method: 'POST', data,
    ...scheduledTaskContext(projectId),
  }),
  retryRun: (projectId, planId, runId, data = {}) => request({
    url: `/v1/projects/${projectId}/scheduled-tasks/${encodeURIComponent(planId)}/runs/${encodeURIComponent(runId)}/retry`,
    method: 'POST', data,
    ...scheduledTaskContext(projectId),
  }),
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
  const name = item.display_name || item.canonical_name || item.name || t('未命名对象')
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
    name: item.term || item.name || t('未命名术语'),
    term_name: item.term || item.name || t('未命名术语'),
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

// 用户 2026-09-29：关系行第二行要显示有信息量的内容（原来只显示与 TAB 重复的「关系」）。
// 关系资产真实字段里没有基数（cardinality），但有 relation_type / confidence / evidence_count / status_label。
const RELATION_KIND_LABELS = {
  semantic: t('语义关系'),
  foreign_key: t('外键关系'),
  inferred: t('推断关系'),
  explicit: t('显式关系'),
  implicit: t('没显式建出来的外键关系'),
  business: t('业务关系'),
}

function normalizeKnowledgeRelation(item) {
  const subject = String(item.subject || item.subject_name || item.subject_object_name || item.source_object_name || item.source || '').trim()
  const predicate = String(item.predicate || item.predicate_name || item.relation_type || item.label || '').trim()
  const object = String(item.object || item.object_name || item.object_object_name || item.target_object_name || item.target || '').trim()
  // 用户 2026-09-29：关系原本**没有 name**，列表里整列显示「未命名关系」。
  // 这里按「主体 + 关系语义 + 客体」合成显示名（展示形式即"某个对象 怎么怎么 另一个对象"）；
  // 主体/客体缺失时不硬造名字，交给消费端回退（避免出现"未命名 关联"这种半截文案）。
  const composed = [subject, predicate || t('关联'), object].filter(Boolean).join(' ')
  const name = String(item.display_name || item.name || '').trim() || ((subject && object) ? composed : '')
  return {
    ...item,
    subject,
    predicate: predicate || item.predicate,
    object,
    source: subject,
    target: object,
    label: predicate || item.predicate,
    name,
    display_name: name,
    relation_display: composed,
    relation_kind_label: RELATION_KIND_LABELS[String(item.relation_type || '').trim()] || '',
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
    name: item.source_name || item.name || item.source_kind || t('知识增强任务'),
    task_name: item.source_name || item.name || t('知识增强任务'),
    source_type: item.source_kind || item.source_type || 'artifact_pack',
    source_name: item.source_name || item.name || t('知识增强任务'),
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

  // ── 项目级共享业务对象（泳道）：A 流程可直接复用 B 流程的业务对象，重命名传播到所有流程 ──
  listFlowParticipants: (projectId) => request({
    url: '/v1/knowledge/flow-participants',
    method: 'GET',
    params: { project_id: projectId },
  }).then((res) => ensureListPayload(res, 'items', item => ({ id: item.id, name: item.name }))),

  createFlowParticipant: (projectId, name) => request({
    url: '/v1/knowledge/flow-participants',
    method: 'POST',
    params: { project_id: projectId },
    data: { name },
  }),

  renameFlowParticipant: (projectId, participantId, name) => request({
    url: `/v1/knowledge/flow-participants/${participantId}`,
    method: 'PUT',
    params: { project_id: projectId },
    data: { name },
  }),

  deleteFlowParticipant: (projectId, participantId) => request({
    url: `/v1/knowledge/flow-participants/${participantId}`,
    method: 'DELETE',
    params: { project_id: projectId },
  }),

  syncFlowParticipants: (projectId) => request({
    url: '/v1/knowledge/flow-participants/sync',
    method: 'POST',
    params: { project_id: projectId },
  }),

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
    // 该接口会**同步解析**所选文档（几十 MB 的 PDF/Excel 可达数分钟），后端此时还在正常解析；
    // 默认 30s 会让前端先断开（真机表现：nginx 记 499、界面「请求超时」，但后端其实还在跑）。
    // 给足时间，超时文案也明确「仍在后台处理」，不要把长任务误报成失败。
    timeout: 600000,
    timeoutMessage: t('文档仍在解析入库，请稍候（大文件可能需要几分钟），完成后可在知识资产中查看。'),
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

  pauseExtractionJob: (projectId, jobId) => request({
    url: `/v1/knowledge/extraction-jobs/${jobId}/pause`,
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

  batchDeleteKnowledgeObjects: (projectId, objectIds) => request({
    url: '/v1/knowledge/objects/batch-delete',
    method: 'POST',
    params: { project_id: projectId },
    data: { object_ids: objectIds },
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

  // 手动把流程沉淀为知识资产（保存时后端自动执行；历史流程可一键同步，幂等）
  syncFlowCandidates: (projectId, flowId) => request({
    url: `/v1/knowledge/flows/${flowId}/sync-candidates`,
    method: 'POST',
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

  // 文档抽取下钻：文档 → 分片 → 知识 → 本体（全部为确定性统计，不触发模型）
  listDocumentCoverage: (projectId, params = {}) => request({
    url: '/v1/knowledge/documents',
    method: 'GET',
    params: { project_id: projectId, ...params },
    silentError: true,
  }),

  getDocumentChunks: (projectId, sourceId, params = {}) => request({
    url: `/v1/knowledge/documents/${sourceId}/chunks`,
    method: 'GET',
    params: { project_id: projectId, ...params },
    silentError: true,
  }),

  getDocumentIndexPolicy: (projectId, sourceId) => request({
    url: `/v1/knowledge/documents/${sourceId}/index-policy`,
    method: 'GET',
    params: { project_id: projectId },
    silentError: true,
  }),

  updateDocumentIndexPolicy: (projectId, sourceId, data = {}) => request({
    url: `/v1/knowledge/documents/${sourceId}/index-policy`,
    method: 'PUT',
    data: { project_id: projectId, ...data },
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
  createRun: (data) => request({ url: '/v1/quality/runs', method: 'POST', data }),

  startRun: (data) => request({ url: '/v1/quality/runs/start', method: 'POST', data }),

  getRun: (runId) => request({ url: `/v1/quality/runs/${encodeURIComponent(runId)}`, method: 'GET' }),

  pauseRun: (runId) => request({ url: `/v1/quality/runs/${encodeURIComponent(runId)}/pause`, method: 'POST' }),

  resumeRun: (runId) => request({ url: `/v1/quality/runs/${encodeURIComponent(runId)}/resume`, method: 'POST' }),

  cancelRun: (runId) => request({ url: `/v1/quality/runs/${encodeURIComponent(runId)}/cancel`, method: 'POST' }),

  requestSummary: (runId) => request({ url: `/v1/quality/runs/${encodeURIComponent(runId)}/summary`, method: 'POST' }),

  listFindings: (params) => request({ url: '/v1/quality/findings', method: 'GET', params }),

  findingBatchOptions: (projectId, datasourceId) =>
    request({ url: '/v1/quality/findings/batch/options', method: 'GET', params: { project_id: projectId, datasource_id: datasourceId }, silentError: true }),

  previewFindingBatch: (projectId, data) =>
    request({ url: '/v1/quality/findings/batch/preview', method: 'POST', params: { project_id: projectId }, data, silentError: true }),

  applyFindingBatch: (projectId, data) =>
    request({ url: '/v1/quality/findings/batch/apply', method: 'POST', params: { project_id: projectId }, data, silentError: true }),

  findingsSummary: (projectId) => request({ url: '/v1/quality/findings/summary', method: 'GET', params: { project_id: projectId } }),

  updateFindingStatus: (findingId, data, projectId) =>
    request({ url: `/v1/quality/findings/${encodeURIComponent(findingId)}/status`, method: 'PATCH', params: { project_id: projectId }, data }),

  getTrends: (projectId, limit) => request({ url: '/v1/quality/trends', method: 'GET', params: { project_id: projectId, limit } }),

  getSuggestions: (projectId) => request({ url: '/v1/quality/suggestions', method: 'GET', params: { project_id: projectId } }),

  getDimensions: () => request({ url: '/v1/quality/dimensions', method: 'GET' }),

  getLevels: () => request({ url: '/v1/quality/levels', method: 'GET' }),

  getLatestReport: (projectId, datasourceId, qualityRunId = null) =>
    request({ url: '/v1/quality/reports/latest', method: 'GET', params: { project_id: projectId, datasource_id: datasourceId, ...(qualityRunId ? { quality_run_id: qualityRunId } : {}) } }),

  listReports: (projectId, datasourceId = null, limit = 20) =>
    request({ url: '/v1/quality/reports', method: 'GET', params: { project_id: projectId, ...(datasourceId ? { datasource_id: datasourceId } : {}), limit } }),

  // 业务键确认（可识别性身份依据回填）：GET 读取、PUT 保存/清除
  getIdentityKeys: (projectId, datasourceId) =>
    request({ url: '/v1/quality/identity-keys', method: 'GET', params: { project_id: projectId, datasource_id: datasourceId } }),

  upsertIdentityKeys: (data) => request({ url: '/v1/quality/identity-keys', method: 'PUT', data }),

  // 业务口径沉淀：从受控样本推断枚举/范围候选，采纳后回填本体属性契约
  getConstraintSuggestions: (projectId, datasourceId, limit = 60) =>
    request({ url: '/v1/quality/constraint-suggestions', method: 'GET', params: { project_id: projectId, datasource_id: datasourceId, limit } }),

  applyConstraintSuggestions: (data) => request({ url: '/v1/quality/constraint-suggestions/apply', method: 'PUT', data }),

  // 数据来源级采样预算（每次评估每表最多拉取行数）
  getSamplingConfig: (projectId, datasourceId) =>
    request({ url: '/v1/quality/sampling-config', method: 'GET', params: { project_id: projectId, datasource_id: datasourceId } }),

  updateSamplingConfig: (data) => request({ url: '/v1/quality/sampling-config', method: 'PUT', data }),

  // 准确性比对基准：要检查的字段与权威清单（文件型数据来源字段）配对，逐行核对值域
  getReferenceBindings: (projectId, datasourceId) =>
    request({ url: '/v1/quality/reference-bindings', method: 'GET', params: { project_id: projectId, datasource_id: datasourceId } }),

  updateReferenceBindings: (data) => request({ url: '/v1/quality/reference-bindings', method: 'PUT', data }),
}

// ========== 文件接入确定性流水线 API（Phase 2） ==========
export const fileOnboarding = {
  startJob: (data) => request({ url: '/v1/file-onboarding/jobs', method: 'POST', data }),

  getJob: (jobId) => request({ url: `/v1/file-onboarding/jobs/${encodeURIComponent(jobId)}`, method: 'GET' }),

  listJobs: (params) => request({ url: '/v1/file-onboarding/jobs', method: 'GET', params }),

  answerDecision: (jobId, decisionId, answer) =>
    request({ url: `/v1/file-onboarding/jobs/${encodeURIComponent(jobId)}/decisions/${encodeURIComponent(decisionId)}/answer`, method: 'POST', data: { answer } }),

  retryJob: (jobId) => request({ url: `/v1/file-onboarding/jobs/${encodeURIComponent(jobId)}/retry`, method: 'POST' }),

  cancelJob: (jobId) => request({ url: `/v1/file-onboarding/jobs/${encodeURIComponent(jobId)}/cancel`, method: 'POST' }),

  pauseJob: (jobId) => request({ url: `/v1/file-onboarding/jobs/${encodeURIComponent(jobId)}/pause`, method: 'POST' }),

  resumeJob: (jobId) => request({ url: `/v1/file-onboarding/jobs/${encodeURIComponent(jobId)}/resume`, method: 'POST' }),

  // 模板化 Excel 确定性接入：解析 + 写结构 + 行物化（无 AI）
  templateIngest: (data) => request({ url: '/v1/file-onboarding/template-ingest', method: 'POST', data }),

  // 模板化 Excel 格式预检：返回问题清单（sheet/行/列）与解析预览，不写入数据
  templateCheck: (data) => request({ url: '/v1/file-onboarding/template-check', method: 'POST', data }),

  // 表头结构推荐：上传文件（不落盘）→ 返回「每行是什么 + 数据从第几行开始」的推荐值与前几行预览
  templateLayoutSuggestion: (file, projectId) => {
    const formData = new FormData()
    formData.append('file', file)
    // 不要手写 Content-Type：multipart 的 boundary 必须由浏览器/axios 生成，
    // 写死 'multipart/form-data' 会让后端解析不出文件内容（实测报 "File is not a zip file"）。
    return request({
      url: '/v1/file-onboarding/template-layout-suggestion',
      method: 'POST',
      data: formData,
      params: { project_id: projectId },
      timeout: 120000,
    })
  },

  // 下载模板化 Excel 接入模板文件
  downloadTemplate: (templateKey) => request({ url: `/v1/file-onboarding/templates/${encodeURIComponent(templateKey)}`, method: 'GET', responseType: 'blob' }),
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
  // 用户 2026-10-10：解锁被锁定的账号（只清登录失败计数与锁定截止时间，不动密码、不踢会话）。
  // 后端权限点是独立的 `system.user.unlock`（安全管理员 + 系统管理员），与"编辑用户"分开。
  unlock: (userId) => request({ url: `/v1/users/${userId}/unlock`, method: 'POST' }),
  resetPassword: (userId) => request({ url: `/v1/users/${userId}/reset-password`, method: 'POST' }),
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

export const trainingInvitations = {
  list: () => request({ url: '/v1/auth/training-invitations', method: 'GET' }),
  create: (data) => request({ url: '/v1/auth/training-invitations', method: 'POST', data }),
  update: (invitationId, data) => request({ url: `/v1/auth/training-invitations/${invitationId}`, method: 'PUT', data })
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

export const systemLogs = {
  getCatalog: (signal) => request({ url: '/v1/system/logs/catalog', method: 'GET', silentError: true, noCache: true, signal }),
  list: (params, signal) => request({ url: '/v1/system/logs', method: 'GET', params, silentError: true, noCache: true, signal }),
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
  getSnapshot: () => request({ url: '/v1/system/settings/snapshot', method: 'GET' }),
  getRuntimePerformance: () => request({ url: '/v1/system/runtime-performance', method: 'GET' }),
  updateRuntimePerformance: (data) => request({ url: '/v1/system/runtime-performance', method: 'PUT', data }),
  reportBrowserError: (data) => request({ url: '/v1/system/browser-diagnostics', method: 'POST', data, silentError: true }),
}

export const license = {
  getStatus: (config = {}) => request({ url: '/v1/license/status', method: 'GET', ...config }),
  getMachineCode: () => request({ url: '/v1/license/machine-code', method: 'GET' }),
  activate: (payload) => request({ url: '/v1/license/activate', method: 'POST', data: typeof payload === 'string' ? { lic: payload } : payload }),
}

export const plugins = {
  list: (config = {}) => request({ url: '/v1/plugins', method: 'GET', ...config }),
  listPackages: () => request({ url: '/v1/plugins/packages', method: 'GET' }),
  downloadTemplate: () => request({
    url: '/v1/plugins/packages/template',
    method: 'GET',
    timeout: 120000,
  }),
  downloadManual: () => request({
    url: '/v1/plugins/manual',
    method: 'GET',
    timeout: 120000,
  }),
  registerRemoteService: (data) => request({ url: '/v1/plugins/remote-services', method: 'POST', data }),
  uploadPackage: (file, pluginName = '') => {
    const formData = new FormData()
    formData.append('file', file)
    // 版本库（2026-10-16 合入）：上传时可指定插件稳定身份，避免从文件名猜
    if (pluginName) formData.append('plugin_name', pluginName)
    return request({
      url: '/v1/plugins/packages/upload',
      method: 'POST',
      data: formData,
      // 插件包上限 50MiB，单次 multipart 上传，默认 30s 在慢网下不够。
      timeout: 300000,
    })
  },
  activatePackageVersion: (pluginName, version) => request({
    url: `/v1/plugins/packages/${encodeURIComponent(pluginName)}/versions/${encodeURIComponent(version)}/activate`,
    method: 'POST',
  }),
  downloadPackageVersion: (pluginName, version) => request({
    url: `/v1/plugins/packages/${encodeURIComponent(pluginName)}/versions/${encodeURIComponent(version)}/download`,
    method: 'GET',
    timeout: 120000,
  }),
  deletePackageVersion: (pluginName, version) => request({
    url: `/v1/plugins/packages/${encodeURIComponent(pluginName)}/versions/${encodeURIComponent(version)}`,
    method: 'DELETE',
  }),
  deleteExternalPackage: (pluginName) => request({
    url: `/v1/plugins/packages/${encodeURIComponent(pluginName)}`,
    method: 'DELETE',
  }),
  deleteRemoteService: (pluginName) => request({
    url: `/v1/plugins/remote-services/${encodeURIComponent(pluginName)}`,
    method: 'DELETE',
  }),
  // 目标插件清单走平台统一出口（浏览器不直连独立服务内部地址，2026-10-16）。
    listSyncExtensions: () => request({ url: '/v1/plugins/sync-extensions', method: 'GET', silentError: true }),
    setSyncExtension: enabled => request({ url: '/v1/plugins/sync-extensions/script-dag', method: 'PUT', data: { enabled } }),
    uninstallSyncExtension: () => request({ url: '/v1/plugins/sync-extensions/script-dag', method: 'DELETE' }),
    listTargetPlugins: () => request({
    url: '/v1/plugins/target-plugins',
    method: 'GET',
    silentError: true,
  }),
  uploadTargetPackage: (file, targetType = '') => {
    const formData = new FormData()
    formData.append('file', file)
    if (targetType) formData.append('target_type', targetType)
    return request({
      url: '/v1/plugins/target-packages/upload',
      method: 'POST',
      data: formData,
      timeout: 120000,
    })
  },
  activateTargetPackageVersion: (targetType, version) => request({
    url: `/v1/plugins/target-packages/${encodeURIComponent(targetType)}/versions/${encodeURIComponent(version)}/activate`,
    method: 'POST',
  }),
  downloadTargetPackageVersion: (targetType, version) => request({
    url: `/v1/plugins/target-packages/${encodeURIComponent(targetType)}/versions/${encodeURIComponent(version)}/download`,
    method: 'GET',
    timeout: 120000,
  }),
  deleteTargetPackageVersion: (targetType, version) => request({
    url: `/v1/plugins/target-packages/${encodeURIComponent(targetType)}/versions/${encodeURIComponent(version)}`,
    method: 'DELETE',
  }),
  deleteExternalTargetPackage: (targetType) => request({
    url: `/v1/plugins/target-packages/${encodeURIComponent(targetType)}`,
    method: 'DELETE',
  }),
  enable: (pluginName) => request({ url: `/v1/plugins/${encodeURIComponent(pluginName)}/enable`, method: 'POST' }),
  disable: (pluginName) => request({ url: `/v1/plugins/${encodeURIComponent(pluginName)}/disable`, method: 'POST' }),
  getTargetPlugins: (apiBaseUrl, config = {}) => request({
    url: `${String(apiBaseUrl || '').replace(/\/$/, '')}/application/target-plugins`,
    method: 'GET',
    silentError: true,
    ...config,
  }),
  enableTargetPlugin: (apiBaseUrl, targetType) => request({
    url: `${String(apiBaseUrl || '').replace(/\/$/, '')}/application/target-plugins/${encodeURIComponent(targetType)}/enable`,
    method: 'POST',
  }),
  disableTargetPlugin: (apiBaseUrl, targetType) => request({
    url: `${String(apiBaseUrl || '').replace(/\/$/, '')}/application/target-plugins/${encodeURIComponent(targetType)}/disable`,
    method: 'POST',
  }),
}

export const sso = {
  consume: (ticket) => request({ url: '/v1/sso/consume', method: 'POST', data: { ticket } }),
  getEntryContext: (entryContextId) => request({
    url: `/v1/sso/ontology-modeling/entry-contexts/${encodeURIComponent(entryContextId)}`,
    method: 'GET',
  }),
  listEligibleProjects: (entryContextId) => request({
    url: `/v1/sso/ontology-modeling/entry-contexts/${encodeURIComponent(entryContextId)}/eligible-projects`,
    method: 'GET',
  }),
  bindNamespace: (entryContextId, data) => request({
    url: `/v1/sso/ontology-modeling/entry-contexts/${encodeURIComponent(entryContextId)}/binding`,
    method: 'POST',
    data,
  }),
  rebindNamespace: (entryContextId, data) => request({
    url: `/v1/sso/ontology-modeling/entry-contexts/${encodeURIComponent(entryContextId)}/binding`,
    method: 'PUT',
    data,
  }),
  changeBindingStatus: (entryContextId, data) => request({
    url: `/v1/sso/ontology-modeling/entry-contexts/${encodeURIComponent(entryContextId)}/binding/status`,
    method: 'PATCH',
    data,
  }),
  getBindingHistory: (entryContextId) => request({
    url: `/v1/sso/ontology-modeling/entry-contexts/${encodeURIComponent(entryContextId)}/binding/history`,
    method: 'GET',
  }),
  // 问数跳转落点：多项目时列出「本人可进入的项目」
  getProjectEntry: (entryContextId) => request({
    url: `/v1/sso/project-entry/${encodeURIComponent(entryContextId)}`,
    method: 'GET',
  }),
}

// 数据同步默认目标系统：系统级多类型默认配置 + 业务域绑定（口径见
// docs/integration/2026-09-21-问数业务域与默认目标系统方案.md）
export const smartqaIntegration = {
  getDefaultTargets: () => request({
    url: '/v1/integrations/smartqa/default-targets',
    method: 'GET',
  }),
  updateDefaultTargets: (systems) => request({
    url: '/v1/integrations/smartqa/default-targets',
    method: 'PUT',
    data: { systems },
  }),
  // 给数据同步「添加目标系统」弹框的预填数据（非敏感字段 + 项目已配目标）
  prefillDefaultTargets: (projectId) => request({
    url: '/v1/integrations/smartqa/default-targets/prefill',
    method: 'GET',
    params: { project_id: projectId },
    silentError: true,
  }),
  getMyDomain: () => request({
    url: '/v1/integrations/smartqa/domains/me',
    method: 'GET',
    silentError: true,
  }),
  ensureMyDomain: () => request({
    url: '/v1/integrations/smartqa/domains/ensure',
    method: 'POST',
    timeout: 90000,
  }),
  // 按系统级默认目标给项目补齐各类目标（用户免配地址/账号密码）
  ensureProjectTarget: (projectId) => request({
    url: '/v1/integrations/smartqa/targets/ensure',
    method: 'POST',
    params: { project_id: projectId },
    timeout: 90000,
    silentError: true,
  }),
}

// ========== 数据同步开发工作区（AI 工具/右栏共用） ==========
export const syncDevelopment = {
  overview: (projectId) => request({
    url: '/v1/application/execution/overview',
    method: 'GET',
    params: { project_id: projectId },
    silentError: true,
  }),
  asset: (projectId, assetId) => request({
    url: `/v1/application/execution/assets/${encodeURIComponent(assetId)}`,
    method: 'GET',
    params: { project_id: projectId },
  }),
  publishScript: (projectId, data) => request({
    url: '/v1/application/execution/scripts',
    method: 'POST',
    params: { project_id: projectId },
    data,
  }),
  testRunScript: (projectId, assetId, data = {}) => request({
    url: `/v1/application/execution/scripts/${encodeURIComponent(assetId)}/test-runs`,
    method: 'POST',
    params: { project_id: projectId },
    data,
  }),
  publishFlow: (projectId, data) => request({
    url: '/v1/application/execution/dags',
    method: 'POST',
    params: { project_id: projectId },
    data,
  }),
  listSchedules: (projectId) => request({
    url: '/v1/application/execution/schedules',
    method: 'GET',
    params: { project_id: projectId },
    silentError: true,
  }),
  scheduleFlow: (projectId, flowId, data) => request({
    url: `/v1/application/execution/dags/${encodeURIComponent(flowId)}/schedules`,
    method: 'POST',
    params: { project_id: projectId },
    data,
  }),
  setScheduleEnabled: (projectId, scheduleId, enabled) => request({
    url: `/v1/application/execution/schedules/${encodeURIComponent(scheduleId)}/${enabled ? 'enable' : 'disable'}`,
    method: 'POST',
    params: { project_id: projectId },
  }),
  runScheduleNow: (projectId, scheduleId) => request({
    url: `/v1/application/execution/schedules/${encodeURIComponent(scheduleId)}/run-now`,
    method: 'POST',
    params: { project_id: projectId },
  }),
  runFlow: (projectId, flowId, dryRun = false) => request({
    url: `/v1/application/execution/dags/${encodeURIComponent(flowId)}/runs`,
    method: 'POST',
    params: { project_id: projectId },
    data: { dry_run: Boolean(dryRun) },
  }),
  readRun: (projectId, runId, nodeId) => request({
    url: `/v1/application/execution/runs/${encodeURIComponent(runId)}`,
    method: 'GET',
    params: { project_id: projectId, ...(nodeId ? { node_id: nodeId } : {}) },
  }),
  cancelRun: (projectId, runId) => request({
    url: `/v1/application/execution/runs/${encodeURIComponent(runId)}/cancel`,
    method: 'POST',
    params: { project_id: projectId },
  }),
  listTargets: (projectId) => request({
    url: '/v1/application/targets',
    method: 'GET',
    params: { project_id: projectId },
    silentError: true,
  }),
}

// ========== 数据同步任务（ReleaseBatch 只读摘要） ==========
// 左栏「数据同步」行右侧的任务胶囊用它轮询：进行中/失败计数 + 最近若干批次。
export const dataSyncRuns = {
  list: (projectId, params = {}) => request({
    url: '/v1/data-sync/runs',
    method: 'GET',
    params: { project_id: projectId, ...params },
    silentError: true,
  }),
}

const encodeSkillFilePath = (filePath) => String(filePath || '').split('/').map(encodeURIComponent).join('/')

// ========== Skills API ==========
export const skills = {
  list: (params, options = {}) => request({ url: '/v1/skills', method: 'GET', params, noCache: options.noCache }),

  get: (skillId) => request({ url: `/v1/skills/${skillId}`, method: 'GET' }),

  getContent: (skillId) => request({ url: `/v1/skills/${skillId}/content`, method: 'GET' }),

  getFiles: (skillId, params) => request({ url: `/v1/skills/${skillId}/files`, method: 'GET', params }),

  listBuiltinMarkdown: (skillId) => request({ url: `/v1/skills/${encodeURIComponent(skillId)}/builtin-markdown`, method: 'GET', noCache: true }),

  getBuiltinMarkdown: (skillId, filePath) => request({ url: `/v1/skills/${encodeURIComponent(skillId)}/builtin-markdown/file`, method: 'GET', params: { file_path: filePath }, noCache: true }),

  saveBuiltinMarkdown: (skillId, data) => request({ url: `/v1/skills/${encodeURIComponent(skillId)}/builtin-markdown/file`, method: 'PUT', data }),

  getFileContent: (skillId, filePath, params) => request({ url: `/v1/skills/${skillId}/files/${encodeSkillFilePath(filePath)}`, method: 'GET', params }),

  updateFile: (skillId, data) => request({ url: `/v1/skills/${skillId}/files`, method: 'PUT', data }),

  getReferences: (skillId) => request({ url: `/v1/skills/${skillId}/references`, method: 'GET' }),

  getReferenceContent: (skillId, refName) => request({ url: `/v1/skills/${skillId}/references/${encodeURIComponent(refName)}`, method: 'GET' }),

  getScripts: (skillId) => request({ url: `/v1/skills/${skillId}/scripts`, method: 'GET' }),

  getScriptContent: (skillId, scriptName) => request({ url: `/v1/skills/${skillId}/scripts/${encodeURIComponent(scriptName)}`, method: 'GET' }),

  importSkill: (file, projectId, scope) => {
    const fd = new FormData(); fd.append('file', file);
    const params = {};
    if (projectId) params.project_id = projectId;
    if (scope) params.scope = scope;
    return request({ url: '/v1/skills/import', method: 'POST', data: fd, params });
  },
  create: (data) => request({ url: '/v1/skills/create', method: 'POST', data }),
  delete: (skillId, params) => request({ url: `/v1/skills/${skillId}`, method: 'DELETE', params }),
  download: (skillId, params) => request({ url: `/v1/skills/${skillId}/download`, method: 'GET', params, responseType: 'blob' }),
}

export const promptAssets = {
  list: (params) => request({ url: '/v1/prompt-assets', method: 'GET', params }),
  get: (promptKey) => request({ url: `/v1/prompt-assets/${encodeURIComponent(promptKey)}`, method: 'GET' }),
}

// ========== Tool Management API ==========
export const toolManagement = {
  list: (params) => request({ url: '/v1/tools', method: 'GET', params }),

  get: (toolKey) => request({ url: `/v1/tools/${toolKey}`, method: 'GET' }),

  listCategories: () => request({ url: '/v1/tools/categories', method: 'GET' }),

  listToolsets: () => request({ url: '/v1/tools/toolsets', method: 'GET' }),

  reload: () => request({ url: '/v1/tools/reload', method: 'POST' }),
}

// ========== AI Agents API（用户自定义 Agent，2026-11-02） ==========
/**
 * AI 治理中心「Agent」分区的 API client（方案 docs/ai-harness-redesign/2026-11-02-通用Agent平台改造与评测方案.md §5）。
 *
 * 契约（与 WS-D1 / agent-backend 对齐）：
 * - `list` 返回 `data.items`（scope=builtin|mine|project|all）；内置 Agent 只读，`is_builtin=true`。
 * - `tool_keys` / `skill_keys`：`null` = 全量（按用户权限与项目边界收敛），`[]` = 不给。
 * - 内置 Agent 的 update/delete 由后端 403 拒绝，前端只做「查看」。
 * - 会话入口走 `POST /v1/ai/conversations` 带 `agent_key`（由 runtime store 统一创建会话，
 *   见 `stores/ai-runtime.ts` 的 `createWorkbenchConversationForAgent`）。
 */
export const aiAgents = {
  list: (params) => request({ url: '/v1/ai/agents', method: 'GET', params, silentError: true }),

  get: (agentId) => request({
    url: `/v1/ai/agents/${encodeURIComponent(agentId)}`,
    method: 'GET',
    silentError: true,
  }),

  create: (data) => request({ url: '/v1/ai/agents', method: 'POST', data }),

  update: (agentId, data) => request({
    url: `/v1/ai/agents/${encodeURIComponent(agentId)}`,
    method: 'PUT',
    data,
  }),

  delete: (agentId) => request({
    url: `/v1/ai/agents/${encodeURIComponent(agentId)}`,
    method: 'DELETE',
  }),

  publish: (agentId, data = {}) => request({
    url: `/v1/ai/agents/${encodeURIComponent(agentId)}/publish`,
    method: 'POST',
    data,
  }),

  versions: (agentId) => request({
    url: `/v1/ai/agents/${encodeURIComponent(agentId)}/versions`,
    method: 'GET',
    silentError: true,
  }),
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

// ========== 行业知识素材包 API ==========
export const industryKnowledge = {
  listPacks: (params = {}) => request({ url: '/v1/industry-knowledge/packs', method: 'GET', params }),
  getPack: (packId) => request({ url: `/v1/industry-knowledge/packs/${packId}`, method: 'GET' }),
  importPack: (data) => request({ url: '/v1/industry-knowledge/packs/import', method: 'POST', data }),
  exportPack: (packId) => request({ url: `/v1/industry-knowledge/packs/${packId}/export`, method: 'GET' }),
  updatePack: (packId, data) => request({ url: `/v1/industry-knowledge/packs/${packId}`, method: 'PUT', data }),
  deletePack: (packId) => request({ url: `/v1/industry-knowledge/packs/${packId}`, method: 'DELETE' }),
  createAsset: (packId, data) => request({ url: `/v1/industry-knowledge/packs/${packId}/assets`, method: 'POST', data }),
  updateAsset: (packId, assetId, data) => request({ url: `/v1/industry-knowledge/packs/${packId}/assets/${assetId}`, method: 'PUT', data }),
  deleteAsset: (packId, assetId) => request({ url: `/v1/industry-knowledge/packs/${packId}/assets/${assetId}`, method: 'DELETE' }),
  generatePack: (data) => request({ url: '/v1/industry-knowledge/generation-jobs', method: 'POST', data }),
  getGenerationJob: (jobKey) => request({ url: `/v1/industry-knowledge/generation-jobs/${jobKey}`, method: 'GET' }),
  getProjectContext: (projectId, params = {}) => request({ url: `/v1/industry-knowledge/projects/${projectId}/context`, method: 'GET', params }),
  getProjectUsageSummary: (projectId) => request({ url: `/v1/industry-knowledge/projects/${projectId}/usage-summary`, method: 'GET' }),
  comparePack: (projectId, packId) => request({ url: `/v1/industry-knowledge/projects/${projectId}/packs/${packId}/compare`, method: 'GET' }),
  bindPack: (data) => request({ url: '/v1/industry-knowledge/bindings', method: 'POST', data }),
  unbindPack: (data) => request({ url: '/v1/industry-knowledge/bindings', method: 'DELETE', data }),
  adoptAssets: (data) => request({ url: '/v1/industry-knowledge/adoptions', method: 'POST', data }),
  applyOperation: (data) => request({ url: '/v1/industry-knowledge/operations', method: 'POST', data }),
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
  getGraph: (industryId) => request({ url: `/v1/model-library/industries/${industryId}/graph`, method: 'GET' }),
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



async function listBusinessQuestionsAll(params = {}) {
  const { limit, offset, ...query } = params || {}
  if (limit !== undefined || offset !== undefined) {
    return request({ url: '/v1/knowledge/questions', method: 'GET', params })
  }
  const pageSize = 200
  const items = []
  const seen = new Set()
  let start = 0
  let total = 0
  let exhausted = false
  for (let pageIndex = 0; pageIndex < 1000; pageIndex += 1) {
    const page = await request({
      url: '/v1/knowledge/questions',
      method: 'GET',
      params: { ...query, offset: start, limit: pageSize },
    })
    const rows = Array.isArray(page?.items) ? page.items : []
    for (const row of rows) {
      const key = String(row?.question_id ?? row?.questionId ?? row?.id ?? '').trim()
      if (key) {
        if (seen.has(key)) continue
        seen.add(key)
      }
      items.push(row)
    }
    total = Math.max(total, Number(page?.total ?? 0))
    if (!rows.length) {
      exhausted = true
      break
    }
    if (total > 0 && items.length >= total) break
    const next = Number(page?.next_offset)
    const nextOffset = Number.isFinite(next) && next > start
      ? next
      : (rows.length < pageSize ? null : start + pageSize)
    if (nextOffset == null || nextOffset <= start) {
      exhausted = true
      break
    }
    start = nextOffset
  }
  if (exhausted && total > items.length) throw new Error('QUESTION_LIST_INCOMPLETE')
  return { items, total: Math.max(total, items.length), offset: 0, limit: pageSize }
}
// ========== Business Question API ==========
export const businessQuestion = {
  generate: (data) => request({ url: '/v1/knowledge/questions/generate', method: 'POST', data }),
  list: (params) => listBusinessQuestionsAll(params),
  get: (questionId) => request({ url: `/v1/knowledge/questions/${questionId}`, method: 'GET' }),
  create: (data) => request({ url: '/v1/knowledge/questions', method: 'POST', data }),
  update: (questionId, data) => request({ url: `/v1/knowledge/questions/${questionId}`, method: 'PUT', data }),
  delete: (questionId, projectId) => request({ url: `/v1/knowledge/questions/${questionId}`, method: 'DELETE', params: { project_id: projectId } }),
  batchDelete: (projectId, questionIds) => request({ url: '/v1/knowledge/questions/batch-delete', method: 'POST', params: { project_id: projectId }, data: { question_ids: questionIds } }),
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

// ========== Analytics Semantics API ==========
export const analyticsSemantics = {
  list: (params = {}) => request({ url: '/v1/analytics-semantics', method: 'GET', params }),
  create: (data) => request({ url: '/v1/analytics-semantics', method: 'POST', data }),
  update: (assetId, data) => request({ url: `/v1/analytics-semantics/${assetId}`, method: 'PUT', data }),
  delete: (assetId, projectId) => request({ url: `/v1/analytics-semantics/${assetId}`, method: 'DELETE', params: { project_id: projectId } }),
  batchDelete: (projectId, assetIds) => request({ url: '/v1/analytics-semantics/batch-delete', method: 'POST', params: { project_id: projectId }, data: { asset_ids: assetIds } }),
}

// ========== Default export ==========
export default {
  auth,
  projects,
  platform,
  namespaces,
  dataAccess,
  modelingInputs,
  files,
  ontology,
  aiRuntime,
  // 用户 2026-09-30：安全与合规策略（三员/等保，默认关闭）—— **必须在此登记**，
  // 否则 `api.securityPolicy` 为 undefined，面板读取与保存会**静默失败**（页面看着正常、实际没生效）。
  securityPolicy,
  aiExecutionChain,
  aiMonitoring,
  aiQuickTasks,
  helpDocs,
  notifications,
  taskCenter,
  scheduledTasks,
  knowledge,
  rules,
  dashboard,
  quality,
  fileOnboarding,
  cdc,
  users,
  rbac,
  departments,
  trainingInvitations,
  userGroups,
  auditLogs,
  systemSettings,
  systemLogs,
  license,
  plugins,
  sso,
  smartqaIntegration,
  // 用户 2026-10-11：数据同步任务只读摘要（左栏「数据同步」行的任务胶囊轮询）——
  // 未在此登记则 `api.dataSyncRuns` 为 undefined，胶囊会静默拿不到数据。
  dataSyncRuns,
  syncDevelopment,
  skills,
  promptAssets,
  toolManagement,
  // 2026-11-02：AI 治理中心「Agent」分区（用户自定义 Agent）。未在此登记则 `api.aiAgents` 为 undefined。
  aiAgents,
  aiGovernanceDebug,
  evolution,
  industryKnowledge,
  modelLibrary,
  businessQuestion,
  knowledgeQuestions,
  analyticsSemantics,
}






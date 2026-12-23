/**
 * 数据接入 Store - 对接后端 API
 */
import { defineStore } from 'pinia'
import { ref, computed } from 'vue'
import api from '@/api'
import { createLatestRequestCoordinator } from '@/utils/trailingRefreshCoordinator.js'
import { normalizeConnectorSupportMatrix } from '@/utils/apiConnectorCatalog.js'
import { t as i18nT } from '@/i18n'


export const useDataAccessStore = defineStore('dataAccess', () => {
  // ========== 状态 ==========
  const dataSources = ref([])
  const currentSource = ref(null)
  const changes = ref([])
  const sourceChangePolicy = ref(null)
  const sourceChangePolicyRevision = ref('')
  const sourceChangePolicyLoading = ref(false)
  const sourceChangePolicyError = ref(null)
  const cdcTasks = ref([])
  const loading = ref(false)
  const error = ref(null)
  const connectorSupportMatrix = ref({ connectors: [], categories: {} })
  const connectorsLoading = ref(false)
  const connectorsError = ref(null)
  let connectorsRequestGeneration = 0
  // 新建/编辑数据来源弹框控制
  const showCreateModal = ref(false)
  // 知识增强任务状态缓存（用于数据来源列表徽章展示）
  const knowledgeTasks = ref([])  // [{ datasource_id, id, name, type, status, progress }]
  let _taskPollInterval = null
  let _taskPollGeneration = 0
  // 跨模块 AI 执行结果缓存
  const aiModuleResults = ref([])
  const latestModuleResult = ref(null)
  const moduleResultsLoading = ref(false)
  // 业务域标签
  const domainTagFilter = ref(null)
  const projectDomainTags = ref([])
  const dataSourcesRequestCoordinator = createLatestRequestCoordinator()

  function patchDataSource(sourceId, patch = {}) {
    const index = dataSources.value.findIndex(item => item.id === sourceId)
    if (index !== -1) {
      dataSources.value[index] = {
        ...dataSources.value[index],
        ...patch,
      }
    }
    if (currentSource.value?.id === sourceId) {
      currentSource.value = {
        ...currentSource.value,
        ...patch,
      }
    }
  }

  function getDataSourceSnapshot(sourceId) {
    return dataSources.value.find(item => item.id === sourceId)
      || (currentSource.value?.id === sourceId ? currentSource.value : null)
  }

  function buildMergedObservabilitySummary(sourceId, summaryPatch = {}) {
    const current = getDataSourceSnapshot(sourceId)
    return {
      ...(current?.observability_summary || {}),
      ...summaryPatch,
    }
  }

  function resolveSyncTaskStatus(task = null) {
    return task?.status || task?.execution_job_status || ''
  }

  function getDataSourceObservability(source = null) {
    return source?.observability_summary || source?.observability || {}
  }

  function getDataSourceSyncReadiness(source = null) {
    return source?.sync_readiness || source?.syncReadiness || null
  }

  function getLatestSyncTaskFromSource(source = null) {
    return source?.latest_sync_task || getDataSourceObservability(source)?.latest_sync_task || null
  }

  function getLatestCDCTaskFromSource(source = null) {
    return source?.latest_cdc_task
      || getDataSourceObservability(source)?.latest_cdc_task
      || getDataSourceSyncReadiness(source)?.cdc_task
      || null
  }

  function getSchemaRefreshSummaryFromSource(source = null) {
    return getDataSourceObservability(source)?.latest_schema_refresh || null
  }

  function getDriftScanSummaryFromSource(source = null) {
    return getDataSourceObservability(source)?.latest_drift_scan || null
  }

  function getReadinessBlockingReasons(source = null) {
    const readiness = getDataSourceSyncReadiness(source)
    return readiness?.blockers || readiness?.blocking_reasons || []
  }

  function getReadinessWarnings(source = null) {
    return getDataSourceSyncReadiness(source)?.warnings || []
  }

  function getReadinessHighRiskPendingCount(source = null) {
    return Number(getDataSourceSyncReadiness(source)?.pending_high_risk_change_count || 0)
  }

  function isActiveSyncTask(task = null) {
    return ['pending', 'queued', 'running'].includes(resolveSyncTaskStatus(task))
  }

  function getSyncTaskStatusClass(task = null) {
    const status = resolveSyncTaskStatus(task) || 'idle'
    if (['running', 'queued', 'pending'].includes(status)) return 'running'
    if (['success', 'completed', 'finished'].includes(status)) return 'success'
    if (['failed', 'error', 'cancelled', 'stopped'].includes(status)) return 'failed'
    return 'idle'
  }

  function getSyncTaskStatusText(task = null, emptyText = i18nT('未执行')) {
    if (!task) return emptyText
    const status = resolveSyncTaskStatus(task) || 'unknown'
    const statusMap = {
      pending: i18nT('待提交'),
      queued: i18nT('排队中'),
      running: i18nT('运行中'),
      success: i18nT('已完成'),
      completed: i18nT('已完成'),
      finished: i18nT('已完成'),
      failed: i18nT('失败'),
      error: i18nT('失败'),
      stopped: i18nT('已停止'),
      cancelled: i18nT('已取消'),
    }
    return statusMap[status] || status
  }

  function getSyncTaskModeText(task = null, fallbackMode = 'full') {
    const mode = task?.sync_mode || fallbackMode || 'full'
    return mode === 'incremental' ? i18nT('增量同步') : i18nT('全量同步')
  }

  function getSyncTaskTimeValue(task = null) {
    return task?.completed_at || task?.started_at || task?.created_at || null
  }

  function getSyncTaskProgressText(task = null, emptyText = i18nT('暂无执行进度')) {
    if (!task) return emptyText
    return task.progress != null ? i18nT('进度 {0}%', [task.progress]) : emptyText
  }

  function getSyncTaskMainText(task = null, options = {}) {
    if (!task) return options.emptyText || i18nT('暂无同步任务')
    return `${getSyncTaskModeText(task, options.fallbackMode)} / ${task.execution_engine || 'unknown'}`
  }

  function getSyncTaskRuntimeSummary(task = null) {
    return task?.runtime_summary || {}
  }

  function getSyncTaskStageText(task = null, emptyText = i18nT('阶段未知')) {
    const stage = getSyncTaskRuntimeSummary(task)?.stage
    return stage ? i18nT('阶段 {0}', [stage]) : emptyText
  }

  function getSyncTaskRecordsText(task = null, emptyText = i18nT('暂无记录统计')) {
    const records = getSyncTaskRuntimeSummary(task)?.records || task?.records || {}
    const total = records.total
    const written = records.written
    const failed = records.failed
    const parts = []
    if (written != null) parts.push(i18nT('写入 {0}', [written]))
    if (total != null) parts.push(i18nT('总量 {0}', [total]))
    if (failed != null && failed > 0) parts.push(i18nT('失败 {0}', [failed]))
    return parts.length ? parts.join(' / ') : emptyText
  }

  function getSyncTaskCheckpointText(task = null, emptyText = i18nT('无检查点')) {
    const checkpoint = getSyncTaskRuntimeSummary(task)?.checkpoint
    if (!checkpoint?.value) return emptyText
    return checkpoint.type ? i18nT('检查点 {0}:{1}', [checkpoint.type, checkpoint.value]) : i18nT('检查点 {0}', [checkpoint.value])
  }

  function getSyncTaskHeartbeatText(task = null, emptyText = i18nT('暂无心跳')) {
    return getSyncTaskRuntimeSummary(task)?.heartbeat_at || emptyText
  }

  function getSyncTaskRecoveryStrategyText(task = null, emptyText = i18nT('未提供恢复策略')) {
    const recovery = task?.recovery_summary || {}
    const strategy = recovery.strategy
    if (strategy === 'resubmit_with_checkpoint_hint') return i18nT('恢复策略：基于检查点提示重新提交')
    if (strategy === 'restart_from_scratch') return i18nT('恢复策略：从头重新执行')
    return emptyText
  }

  function getSyncTaskRecoveryCheckpointTime(task = null, emptyText = i18nT('无检查点持久化时间')) {
    return task?.recovery_summary?.last_checkpoint_at || emptyText
  }

  function getSyncTaskBatchProgressText(task = null, emptyText = i18nT('暂无批次进度')) {
    const batch = getSyncTaskRuntimeSummary(task)?.batch_progress || task?.batch_progress
    if (!batch?.total) return emptyText
    const current = batch.current || 0
    return i18nT('批次 {0}/{1}', [current, batch.total])
  }

  function getSyncTaskRecordsMetaText(task = null, emptyText = i18nT('记录统计来源未知')) {
    const runtime = getSyncTaskRuntimeSummary(task)
    const source = task?.records_source || runtime?.records_source
    const confidence = task?.records_confidence || runtime?.records_confidence
    if (!source && !confidence) return emptyText
    const sourceText = i18nT('来源平台快照')
    const confidenceText = confidence === 'high' ? i18nT('高可信') : i18nT('中可信')
    return `${sourceText} / ${confidenceText}`
  }

  function getSyncTaskFailureText(task = null, emptyText = i18nT('暂无失败摘要')) {
    const failure = task?.failure_summary || {}
    if (!failure?.has_failure) return emptyText
    const parts = []
    if (failure.last_error) parts.push(i18nT('错误 {0}', [failure.last_error]))
    parts.push(i18nT('重试 {0} 次', [failure.retry_count || 0]))
    return parts.join(' / ')
  }

  function getSyncTaskAuditText(task = null, emptyText = i18nT('暂无审计摘要')) {
    const audit = task?.audit_summary || {}
    if (!audit.current_status && !audit.last_action) return emptyText
    const parts = []
    if (audit.current_status) parts.push(i18nT('状态 {0}', [audit.current_status]))
    if (audit.job_status) parts.push(i18nT('引擎 {0}', [audit.job_status]))
    if (audit.action_count != null) parts.push(i18nT('动作 {0}', [audit.action_count]))
    return parts.join(' / ')
  }

  function buildDataSourceSummaryPatch(datasource = {}) {
    const patch = {}
    const summaryFields = [
      'name',
      'description',
      'type',
      'status',
      'table_count',
      'uploaded_by',
      'uploaded_at',
      'connected_at',
      'created_at',
      'updated_at',
      'mirror_mode',
      'pending_changes',
      'latest_sync_task',
      'latest_cdc_task',
      'observability_summary',
      'sync_readiness',
      'config',
      'tags',
      'domain_tags',
    ]
    summaryFields.forEach((field) => {
      if (datasource[field] !== undefined) {
        patch[field] = datasource[field]
      }
    })
    return patch
  }

  function syncDataSourceSummary(datasource = null) {
    if (!datasource?.id) return
    const patch = buildDataSourceSummaryPatch(datasource)
    if (Object.keys(patch).length > 0) {
      patchDataSource(datasource.id, patch)
    }
  }

  // ========== 计算属性 ==========
  const connectedCount = computed(() => {
    return dataSources.value.filter(s => s.status === 'connected').length
  })

  const disconnectedCount = computed(() => {
    return dataSources.value.filter(s => s.status === 'disconnected').length
  })

  const pendingChanges = computed(() => {
    return changes.value.filter(c => c.status === 'pending').length
  })

  const runningCDCTasks = computed(() => {
    return cdcTasks.value.filter(t => t.status === 'running').length
  })

  // ========== 连接器 ==========

  /**
   * 获取可用连接器列表
   */
  async function fetchConnectors(projectId = null) {
    const requestGeneration = ++connectorsRequestGeneration
    connectorsLoading.value = true
    connectorsError.value = null
    try {
      const response = await api.dataAccess.listConnectors(projectId)
      let body = response?.data || response
      // Some gateways/proxies return an already-serialized JSON body. Keep
      // the support-matrix contract object-shaped so provider metadata is not
      // silently lost while the top-level datasource fallback still renders.
      if (typeof body === 'string') {
        try {
          body = JSON.parse(body)
        } catch {
          body = null
        }
      }
      body = body?.data || body
      if (!body || typeof body !== 'object') {
        throw new Error(i18nT('连接器目录响应无效'))
      }
      connectorSupportMatrix.value = normalizeConnectorSupportMatrix(body)
      return connectorSupportMatrix.value
    } catch (err) {
      connectorsError.value = err.message || i18nT('连接器目录加载失败')
      console.error('Failed to fetch connectors:', err)
      // Keep the last known catalog so an unrelated retry/failure does not
      // erase already available providers from an open workbench.
      return connectorSupportMatrix.value
    } finally {
      if (requestGeneration === connectorsRequestGeneration) {
        connectorsLoading.value = false
      }
    }
  }

  // ========== 数据来源 ==========

  /**
   * 获取数据来源列表
   */
  function fetchDataSources(projectId, params = {}) {
    const requestKey = `project:${projectId}:${JSON.stringify(params || {})}`
    return dataSourcesRequestCoordinator.run(requestKey, async (lifecycle) => {
      loading.value = true
      error.value = null
      try {
        const response = await api.dataAccess.listSources({ project_id: projectId, ...params })
        const payload = response?.data?.sources ? response.data : (response.data || response || {})
        const nextDataSources = payload.sources || []
        if (lifecycle.isCurrent()) {
          dataSources.value = nextDataSources
          if (currentSource.value?.id) {
            const matched = nextDataSources.find(item => item.id === currentSource.value.id)
            if (matched) {
              currentSource.value = {
                ...currentSource.value,
                ...buildDataSourceSummaryPatch(matched),
              }
            }
          }
          // 静默补充知识增强任务状态，避免徽章接口阻塞数据来源列表首屏。
          enrichDataSourcesWithTaskStatus(projectId, lifecycle).catch((err) => {
            console.warn('Failed to enrich data sources with task status:', err)
          })
        }
        return nextDataSources
      } catch (err) {
        if (lifecycle.isCurrent()) error.value = err.message
        console.error('Failed to fetch data sources:', err)
        throw err
      } finally {
        if (lifecycle.isCurrent()) loading.value = false
      }
    })
  }

  async function reconcileDataSourceCatalog(projectId, datasourceIds = []) {
    const response = await api.dataAccess.reconcileSourceCatalog(
      { datasource_ids: datasourceIds },
      projectId,
    )
    return unwrapDataAccessPayload(response)
  }

  async function getDataSourceCatalogTaskStatus(projectId, taskId) {
    const response = await api.dataAccess.getSourceCatalogTaskStatus(taskId, projectId)
    return unwrapDataAccessPayload(response)
  }

  /**
   * 为数据来源列表补充 AI 任务状态（静默执行，供列表徽章使用）
   */
  async function enrichDataSourcesWithTaskStatus(projectId, lifecycle = null) {
    try {
      const response = await api.knowledge.listTasks(projectId)
      const tasks = response.data?.items || response.data || []
      if (lifecycle && !lifecycle.isCurrent()) return
      // 缓存任务列表
      knowledgeTasks.value = tasks.map(t => ({
        datasource_id: t.datasource_id,
        id: t.id,
        name: t.name,
        type: t.source_type || t.source_kind,
        status: t.status,
        progress: t.progress,
      }))
      // 启动后台轮询（仅当有 running 状态任务时）
      if (tasks.some(t => ['pending', 'parsing', 'extracting', 'merging'].includes(t.status))) {
        startTaskPolling(projectId)
      }
    } catch (err) {
      console.warn('Failed to fetch knowledge tasks for badge:', err)
    }
  }

  /**
   * 后台轮询任务状态（低频，仅轮询 running 任务）
   */
  function startTaskPolling(projectId) {
    if (_taskPollInterval) return
    const pollGeneration = ++_taskPollGeneration
    _taskPollInterval = setInterval(async () => {
      try {
        const resp = await api.knowledge.listTasks(projectId)
        if (pollGeneration !== _taskPollGeneration) return
        const tasks = resp.data?.items || resp.data || []
        knowledgeTasks.value = tasks.map(t => ({
          datasource_id: t.datasource_id,
          id: t.id,
          name: t.name,
          type: t.source_type || t.source_kind,
          status: t.status,
          progress: t.progress,
        }))
        // 所有任务都完成则停止轮询
        if (tasks.every(t => !['pending', 'parsing', 'extracting', 'merging'].includes(t.status))) {
          stopTaskPolling()
        }
      } catch (err) {
        // 静默失败
      }
    }, 8000)
  }

  function stopTaskPolling() {
    _taskPollGeneration += 1
    if (_taskPollInterval) {
      clearInterval(_taskPollInterval)
      _taskPollInterval = null
    }
  }

  /**
   * 获取单个数据来源
   */
  async function fetchDataSource(sourceId, projectId) {
    loading.value = true
    error.value = null
    try {
      const response = await api.dataAccess.getSource(sourceId, projectId)
      currentSource.value = response.data || response
      syncDataSourceSummary(currentSource.value)
      return currentSource.value
    } catch (err) {
      error.value = err.message
      console.error('Failed to fetch data source:', err)
      throw err
    } finally {
      loading.value = false
    }
  }

  /**
   * 创建数据来源
   * @param {number} projectId
   * @param {object} sourceData
   */
  async function createDataSource(projectId, sourceData) {
    loading.value = true
    error.value = null
    try {
      const response = await api.dataAccess.createSource(sourceData, projectId)
      const respData = unwrapDataAccessPayload(response)
      const newSource = respData?.datasource || respData?.source || (respData?.id ? respData : null)
      if (newSource?.id) {
        const index = dataSources.value.findIndex(item => String(item.id) === String(newSource.id))
        if (index < 0) dataSources.value.unshift(newSource)
        else dataSources.value.splice(index, 1, newSource)
      }
      // 返回完整响应数据
      return {
        datasource: newSource,
        background_processing: respData?.background_processing || false,
        message: respData?.message || null,
        knowledge_job: respData?.knowledge_job || null,
        _response: response,
      }
    } catch (err) {
      error.value = err.message
      console.error('Failed to create data source:', err)
      throw err
    } finally {
      loading.value = false
    }
  }

  function unwrapDataAccessPayload(response) {
    const body = response?.data !== undefined ? response.data : response
    if (body?.data !== undefined) return body.data
    return body || {}
  }

  async function uploadSourceFile(projectId, file, options = {}) {
    loading.value = true
    error.value = null
    try {
      const response = await api.dataAccess.uploadSourceFile(file, projectId, options)
      return response.data || response
    } catch (err) {
      error.value = err.message
      console.error('Failed to upload source file:', err)
      throw err
    } finally {
      loading.value = false
    }
  }

  async function parseUploadedSourceFile(projectId, payload) {
    loading.value = true
    error.value = null
    try {
      const response = await api.dataAccess.parseUploadedSourceFile(payload, projectId)
      return response.data || response
    } catch (err) {
      error.value = err.message
      console.error('Failed to parse uploaded source file:', err)
      throw err
    } finally {
      loading.value = false
    }
  }

  async function parseDocumentSource(sourceId, projectId, payload = {}) {
    loading.value = true
    error.value = null
    try {
      const response = await api.dataAccess.parseDocumentSource(sourceId, projectId, payload)
      const body = response.data || response
      if (body.datasource?.id) {
        syncDataSourceSummary(body.datasource)
      } else {
        patchDataSource(sourceId, {
          parse_status: body.parse_status || body.status || 'parsing',
          document_parse_status: body.document_parse_status || body.parse_status || body.status || 'parsing',
          section_count: body.section_count,
          chunk_count: body.chunk_count,
        })
      }
      return body
    } catch (err) {
      error.value = err.message
      console.error('Failed to parse document source:', err)
      throw err
    } finally {
      loading.value = false
    }
  }

  /**
   * 更新数据来源
   */
  async function updateDataSource(sourceId, sourceData, projectId) {
    loading.value = true
    error.value = null
    try {
      const response = await api.dataAccess.updateSource(sourceId, sourceData, projectId)
      const updatedSource = response.data || response
      syncDataSourceSummary({ id: sourceId, ...updatedSource })
      if (currentSource.value?.id === sourceId) {
        currentSource.value = {
          ...currentSource.value,
          ...updatedSource,
        }
      }
      return updatedSource
    } catch (err) {
      error.value = err.message
      console.error('Failed to update data source:', err)
      throw err
    } finally {
      loading.value = false
    }
  }

  /**
   * 删除前影响面（只读）：上传原件 / 字段映射 / 知识素材 / 待批准批次。
   */
  async function getDeletionImpact(projectId, datasourceIds) {
    try {
      const response = await api.dataAccess.getDeletionImpact(projectId, datasourceIds)
      return response?.data || response || null
    } catch (err) {
      // 影响面只是提示：拿不到也要让用户能继续删（后端仍会执行清理）。
      console.warn('Failed to load datasource deletion impact:', err)
      return null
    }
  }

  /**
   * 删除数据来源
   * @param {number|string} sourceId
   * @param {number|string} projectId
   * @param {{purgeFiles?: boolean}} [options] 是否同时删除上传原件（默认删除）
   */
  async function deleteDataSource(sourceId, projectId, options = {}) {
    loading.value = true
    error.value = null
    try {
      await api.dataAccess.deleteSource(sourceId, projectId, options?.purgeFiles !== false)
      dataSources.value = dataSources.value.filter(s => s.id !== sourceId)
    } catch (err) {
      error.value = err.message
      console.error('Failed to delete data source:', err)
      throw err
    } finally {
      loading.value = false
    }
  }

  /**
   * 触发 Schema Drift 扫描
   */
  async function scanSchemaDrift(projectId, datasourceId = null, options = {}) {
    loading.value = true
    error.value = null
    try {
      const response = await api.dataAccess.scanSchemaDrift(projectId, datasourceId, options)
      const body = response.data || response
      const results = body.results || []
      for (const item of results) {
        if (item?.datasource_id) {
          patchDataSource(item.datasource_id, {
            sync_readiness: item.sync_readiness,
            observability_summary: buildMergedObservabilitySummary(item.datasource_id, {
              latest_drift_scan: {
                executed_at: new Date().toISOString(),
                status: 'success',
                scanned_tables: item.scanned_tables || 0,
                baseline_tables: item.baseline_tables || 0,
                detected_changes: item.detected_changes || 0,
                new_changes: item.new_changes || 0,
                risk_level: item.risk_level || null,
                mapping_invalidation: item.mapping_invalidation || null,
                compatibility_issue_count: Array.isArray(item.compatibility_issues)
                  ? item.compatibility_issues.length
                  : 0,
              },
            }),
          })
        }
      }
      return body
    } catch (err) {
      error.value = err.message
      console.error('Failed to scan schema drift:', err)
      throw err
    } finally {
      loading.value = false
    }
  }

  async function fetchArtifactBundleDetail(sourceId, bundleId, projectId) {
    loading.value = true
    error.value = null
    try {
      const response = await api.dataAccess.getArtifactBundleDetail(sourceId, bundleId, projectId)
      const body = response.data || response
      return body.data || body
    } catch (err) {
      error.value = err.message
      throw err
    } finally {
      loading.value = false
    }
  }

  async function fetchArtifactBundleItems(sourceId, bundleId, projectId) {
    loading.value = true
    error.value = null
    try {
      const response = await api.dataAccess.listArtifactBundleItems(sourceId, bundleId, projectId)
      const body = response.data || response
      return body.data || body
    } catch (err) {
      error.value = err.message
      throw err
    } finally {
      loading.value = false
    }
  }

  async function fetchPhysicalAssets(sourceId, projectId, params = {}) {
    loading.value = true
    error.value = null
    try {
      const response = await api.dataAccess.listPhysicalAssets(sourceId, projectId, params)
      const body = response.data || response
      return body.data || body
    } catch (err) {
      error.value = err.message
      throw err
    } finally {
      loading.value = false
    }
  }

  async function fetchSchemaSnapshots(sourceId, projectId, params = {}) {
    loading.value = true
    error.value = null
    try {
      const response = await api.dataAccess.listSchemaSnapshots(sourceId, projectId, params)
      const body = response.data || response
      return body.data || body
    } catch (err) {
      error.value = err.message
      throw err
    } finally {
      loading.value = false
    }
  }

  async function fetchSourceCDCStatus(sourceId, projectId) {
    loading.value = true
    error.value = null
    try {
      const response = await api.dataAccess.getSourceCDCStatus(sourceId, projectId)
      const body = response.data || response
      if (body.datasource?.id) {
        syncDataSourceSummary(body.datasource)
      }
      patchDataSource(sourceId, {
        latest_cdc_task: body.task || null,
        sync_readiness: body.sync_readiness || null,
        observability_summary: buildMergedObservabilitySummary(sourceId, {
          latest_cdc_task: body.task || null,
        }),
      })
      return body
    } catch (err) {
      error.value = err.message
      console.error('Failed to fetch source CDC status:', err)
      throw err
    } finally {
      loading.value = false
    }
  }

  async function createSourceCDCTask(sourceId, projectId, taskData = {}) {
    loading.value = true
    error.value = null
    try {
      const response = await api.dataAccess.createSourceCDCTask(sourceId, taskData, projectId)
      const body = response.data || response
      if (body.datasource?.id) {
        syncDataSourceSummary(body.datasource)
      }
      patchDataSource(sourceId, {
        latest_cdc_task: body.task || null,
        sync_readiness: body.sync_readiness || null,
        observability_summary: buildMergedObservabilitySummary(sourceId, {
          latest_cdc_task: body.task || null,
        }),
      })
      return body
    } catch (err) {
      error.value = err.message
      console.error('Failed to create source CDC task:', err)
      throw err
    } finally {
      loading.value = false
    }
  }

  async function operateSourceCDC(sourceId, projectId, action) {
    loading.value = true
    error.value = null
    try {
      const response = await api.dataAccess.operateSourceCDC(sourceId, action, projectId)
      const body = response.data || response
      if (body.datasource?.id) {
        syncDataSourceSummary(body.datasource)
      }
      patchDataSource(sourceId, {
        latest_cdc_task: body.task || null,
        sync_readiness: body.sync_readiness || null,
        observability_summary: buildMergedObservabilitySummary(sourceId, {
          latest_cdc_task: body.task || null,
        }),
      })
      return body
    } catch (err) {
      error.value = err.message
      console.error('Failed to operate source CDC task:', err)
      throw err
    } finally {
      loading.value = false
    }
  }

  async function scanDataChange(sourceId, projectId) {
    loading.value = true
    error.value = null
    try {
      const response = await api.dataAccess.scanDataChange(sourceId, projectId)
      const body = response.data || response
      patchDataSource(sourceId, {
        sync_readiness: body.sync_readiness || null,
      })
      return body
    } catch (err) {
      error.value = err.message
      console.error('Failed to scan source data change:', err)
      throw err
    } finally {
      loading.value = false
    }
  }

  /**
   * 执行源数据分析
   */
  async function analyzeDataSource(sourceId, projectId, payload = {}) {
    loading.value = true
    error.value = null
    try {
      const response = await api.dataAccess.analyzeSource(sourceId, payload, projectId)
      return response.data || response
    } catch (err) {
      error.value = err.message
      console.error('Failed to analyze data source:', err)
      throw err
    } finally {
      loading.value = false
    }
  }

  /**
   * 获取最新产物包
   */
  async function fetchLatestArtifactBundle(sourceId, projectId) {
    loading.value = true
    error.value = null
    try {
      const response = await api.dataAccess.getLatestArtifactBundle(sourceId, projectId)
      return response.data || response
    } catch (err) {
      error.value = err.message
      console.error('Failed to fetch latest artifact bundle:', err)
      throw err
    } finally {
      loading.value = false
    }
  }

  // ========== 变更管理 ==========

  /**
   * 获取变更列表
   */
  async function fetchChanges(projectId, params = {}) {
    loading.value = true
    error.value = null
    try {
      const response = await api.dataAccess.listChanges({ project_id: projectId, ...params })
      changes.value = response.data?.changes || response.data || []
      return changes.value
    } catch (err) {
      error.value = err.message
      console.error('Failed to fetch changes:', err)
      throw err
    } finally {
      loading.value = false
    }
  }

  async function fetchSourceChangePolicy(projectId) {
    sourceChangePolicyLoading.value = true
    sourceChangePolicyError.value = null
    try {
      const response = await api.projects.getSourceChangePolicy(projectId)
      const body = response?.data || response || {}
      sourceChangePolicy.value = body.policy || body.sourceChange || body
      sourceChangePolicyRevision.value = body.policy_revision || body.revision || ''
      return body
    } catch (err) {
      sourceChangePolicyError.value = err.message
      throw err
    } finally {
      sourceChangePolicyLoading.value = false
    }
  }

  async function saveSourceChangePolicy(projectId, policy, expectedRevision = '') {
    sourceChangePolicyLoading.value = true
    sourceChangePolicyError.value = null
    try {
      const payload = {
        policy: policy || {},
        ...(expectedRevision ? { expected_revision: expectedRevision } : {}),
      }
      const response = await api.projects.saveSourceChangePolicy(projectId, payload)
      const body = response?.data || response || {}
      sourceChangePolicy.value = body.policy || body.sourceChange || body
      sourceChangePolicyRevision.value = body.policy_revision || body.revision || ''
      return body
    } catch (err) {
      sourceChangePolicyError.value = err.message
      throw err
    } finally {
      sourceChangePolicyLoading.value = false
    }
  }

  async function fetchManagedRows(datasourceId, tableName, params = {}) {
    loading.value = true
    error.value = null
    try {
      const response = await api.dataAccess.listManagedRows(datasourceId, tableName, params)
      return response.data || response
    } catch (err) {
      error.value = err.message
      throw err
    } finally {
      loading.value = false
    }
  }

  async function updateManagedRow(datasourceId, tableName, rowKey, payload) {
    loading.value = true
    error.value = null
    try {
      const response = await api.dataAccess.updateManagedRow(datasourceId, tableName, rowKey, payload)
      return response.data || response
    } catch (err) {
      error.value = err.message
      throw err
    } finally {
      loading.value = false
    }
  }

  async function applyManagedBatch(datasourceId, tableName, payload) {
    loading.value = true
    error.value = null
    try {
      const response = await api.dataAccess.applyManagedBatch(datasourceId, tableName, payload)
      return response.data || response
    } catch (err) {
      error.value = err.message
      throw err
    } finally {
      loading.value = false
    }
  }

  /**
   * 获取变更详情
   */
  async function fetchChange(changeId) {
    loading.value = true
    error.value = null
    try {
      const response = await api.dataAccess.getChange(changeId)
      return response.data || response
    } catch (err) {
      error.value = err.message
      console.error('Failed to fetch change:', err)
      throw err
    } finally {
      loading.value = false
    }
  }

  /**
   * 创建变更提案
   */
  async function createChangeProposal(projectId, changeData) {
    loading.value = true
    error.value = null
    try {
      const response = await api.dataAccess.createChangeProposal(changeData, projectId)
      const newChange = response.data || response
      changes.value.unshift(newChange)
      return newChange
    } catch (err) {
      error.value = err.message
      console.error('Failed to create change proposal:', err)
      throw err
    } finally {
      loading.value = false
    }
  }

  /**
   * 处理变更
   */
  async function handleChange(changeId, projectId, action, options = {}) {
    loading.value = true
    error.value = null
    try {
      const response = await api.dataAccess.handleChange(changeId, projectId, action)
      const body = response.data || response
      const change = body.change || body
      const index = changes.value.findIndex(c => c.id === changeId)
      if (index !== -1) {
        changes.value[index] = {
          ...changes.value[index],
          ...change,
        }
      }
      if (body.datasource?.id) {
        syncDataSourceSummary(body.datasource)
      }
      return body
    } catch (err) {
      error.value = err.message
      console.error('Failed to handle change:', err)
      throw err
    } finally {
      loading.value = false
    }
  }

  async function previewSourceChangeImpact(changeId, projectId) {
    loading.value = true
    error.value = null
    try {
      const response = await api.dataAccess.previewSourceChangeImpact(changeId, projectId)
      return response?.data || response || {}
    } catch (err) {
      error.value = err.message
      throw err
    } finally {
      loading.value = false
    }
  }

  async function approveSourceChange(changeId, projectId, expectedSnapshotId, confirmationReason = '') {
    loading.value = true
    error.value = null
    try {
      const response = await api.dataAccess.approveSourceChange(
        changeId,
        projectId,
        expectedSnapshotId,
        confirmationReason,
      )
      const body = response?.data || response || {}
      const change = body.change || body
      const index = changes.value.findIndex(item => String(item.id) === String(changeId))
      if (index !== -1) changes.value[index] = { ...changes.value[index], ...change }
      return body
    } catch (err) {
      error.value = err.message
      throw err
    } finally {
      loading.value = false
    }
  }

  async function applySourceChange(changeId, projectId, expectedSnapshotId) {
    loading.value = true
    error.value = null
    try {
      const response = await api.dataAccess.applySourceChange(changeId, projectId, expectedSnapshotId)
      const body = response?.data || response || {}
      const change = body.change || body
      const index = changes.value.findIndex(item => String(item.id) === String(changeId))
      if (index !== -1) changes.value[index] = { ...changes.value[index], ...change }
      return body
    } catch (err) {
      error.value = err.message
      throw err
    } finally {
      loading.value = false
    }
  }

  async function rejectSourceChange(changeId, projectId, reason = '') {
    loading.value = true
    error.value = null
    try {
      const response = await api.dataAccess.rejectSourceChange(changeId, projectId, reason)
      const body = response?.data || response || {}
      const change = body.change || body
      const index = changes.value.findIndex(item => String(item.id) === String(changeId))
      if (index !== -1) changes.value[index] = { ...changes.value[index], ...change }
      return body
    } catch (err) {
      error.value = err.message
      throw err
    } finally {
      loading.value = false
    }
  }

  async function recheckSourceChange(changeId, projectId) {
    loading.value = true
    error.value = null
    try {
      const response = await api.dataAccess.recheckSourceChange(changeId, projectId)
      const body = response?.data || response || {}
      const change = body.change || body
      const index = changes.value.findIndex(item => String(item.id) === String(changeId))
      if (index !== -1) changes.value[index] = { ...changes.value[index], ...change }
      return body
    } catch (err) {
      error.value = err.message
      throw err
    } finally {
      loading.value = false
    }
  }

  // ========== CDC 任务 ==========

  /**
   * 获取 CDC 任务列表
   */
  async function fetchCDCTasks(projectId, params = {}) {
    loading.value = true
    error.value = null
    try {
      const response = await api.cdc.listTasks()
      cdcTasks.value = response.data?.tasks || response.data || []
      return cdcTasks.value
    } catch (err) {
      error.value = err.message
      console.error('Failed to fetch CDC tasks:', err)
      throw err
    } finally {
      loading.value = false
    }
  }

  /**
   * 创建 CDC 任务
   */
  async function createCDCTask(projectId, taskData) {
    loading.value = true
    error.value = null
    try {
      const response = await api.cdc.createTask(taskData)
      const newTask = response.data || response
      cdcTasks.value.unshift(newTask)
      return newTask
    } catch (err) {
      error.value = err.message
      console.error('Failed to create CDC task:', err)
      throw err
    } finally {
      loading.value = false
    }
  }

  /**
   * 启动 CDC 任务
   */
  async function startCDCTask(taskId) {
    loading.value = true
    error.value = null
    try {
      await api.cdc.startTask(taskId)
      const task = cdcTasks.value.find(t => t.id === taskId)
      if (task) {
        task.status = 'running'
      }
    } catch (err) {
      error.value = err.message
      console.error('Failed to start CDC task:', err)
      throw err
    } finally {
      loading.value = false
    }
  }

  /**
   * 暂停 CDC 任务
   */
  async function pauseCDCTask(taskId) {
    loading.value = true
    error.value = null
    try {
      await api.cdc.pauseTask(taskId)
      const task = cdcTasks.value.find(t => t.id === taskId)
      if (task) {
        task.status = 'paused'
      }
    } catch (err) {
      error.value = err.message
      console.error('Failed to pause CDC task:', err)
      throw err
    } finally {
      loading.value = false
    }
  }

  /**
   * 恢复 CDC 任务
   */
  async function resumeCDCTask(taskId) {
    loading.value = true
    error.value = null
    try {
      await api.cdc.resumeTask(taskId)
      const task = cdcTasks.value.find(t => t.id === taskId)
      if (task) {
        task.status = 'running'
      }
    } catch (err) {
      error.value = err.message
      console.error('Failed to resume CDC task:', err)
      throw err
    } finally {
      loading.value = false
    }
  }

  /**
   * 停止 CDC 任务
   */
  async function stopCDCTask(taskId) {
    loading.value = true
    error.value = null
    try {
      await api.cdc.stopTask(taskId)
      const task = cdcTasks.value.find(t => t.id === taskId)
      if (task) {
        task.status = 'stopped'
      }
    } catch (err) {
      error.value = err.message
      console.error('Failed to stop CDC task:', err)
      throw err
    } finally {
      loading.value = false
    }
  }

  /**
   * 删除 CDC 任务
   */
  async function deleteCDCTask(taskId) {
    loading.value = true
    error.value = null
    try {
      await api.cdc.deleteTask(taskId)
      cdcTasks.value = cdcTasks.value.filter(t => t.id !== taskId)
    } catch (err) {
      error.value = err.message
      console.error('Failed to delete CDC task:', err)
      throw err
    } finally {
      loading.value = false
    }
  }

  // ========== 工具方法 ==========

  /**
   * 清除错误
   */
  function clearError() {
    error.value = null
  }

  /**
   * 重置状态
   */
  function reset() {
    dataSourcesRequestCoordinator.invalidate()
    stopTaskPolling()
    dataSources.value = []
    currentSource.value = null
    changes.value = []
    sourceChangePolicy.value = null
    sourceChangePolicyRevision.value = ''
    sourceChangePolicyLoading.value = false
    sourceChangePolicyError.value = null
    cdcTasks.value = []
    knowledgeTasks.value = []
    loading.value = false
    error.value = null
    connectorsLoading.value = false
    connectorsError.value = null
  }

  // ========== 业务域标签 ==========

  async function fetchProjectDomainTags(projectId) {
    try {
      const response = await api.projects.getDomainTags(projectId)
      const body = response.data || response
      projectDomainTags.value = body.tags || []
      return projectDomainTags.value
    } catch (err) {
      console.error('Failed to fetch project domain tags:', err)
      return []
    }
  }

  async function updateSourceDomainTags(sourceId, domainTags) {
    try {
      const response = await api.dataAccess.updateSourceDomainTags(sourceId, domainTags)
      const body = response.data || response
      patchDataSource(sourceId, { domain_tags: body.domain_tags || domainTags })
      return body
    } catch (err) {
      console.error('Failed to update domain tags:', err)
      throw err
    }
  }

  function setDomainTagFilter(tag) {
    domainTagFilter.value = tag || null
  }

  return {
    // 状态
    dataSources,
    currentSource,
    changes,
    sourceChangePolicy,
    sourceChangePolicyRevision,
    sourceChangePolicyLoading,
    sourceChangePolicyError,
    cdcTasks,
    loading,
    error,
    connectorSupportMatrix,
    connectorsLoading,
    connectorsError,
    showCreateModal,

    // 知识任务状态（供列表徽章使用）
    knowledgeTasks,

    // 业务域标签
    domainTagFilter,
    projectDomainTags,

    // 计算属性
    connectedCount,
    disconnectedCount,
    pendingChanges,
    runningCDCTasks,

    // 连接器
    fetchConnectors,

    // 数据来源
    fetchDataSources,
    reconcileDataSourceCatalog,
    getDataSourceCatalogTaskStatus,
    fetchDataSource,
    createDataSource,
    uploadSourceFile,
    parseUploadedSourceFile,
    parseDocumentSource,
    updateDataSource,
    deleteDataSource,
    getDeletionImpact,
    scanSchemaDrift,
    fetchSourceCDCStatus,
    createSourceCDCTask,
    operateSourceCDC,
    scanDataChange,
    getDataSourceObservability,
    getDataSourceSyncReadiness,
    getLatestSyncTaskFromSource,
    getLatestCDCTaskFromSource,
    getSchemaRefreshSummaryFromSource,
    getDriftScanSummaryFromSource,
    getReadinessBlockingReasons,
    getReadinessWarnings,
    getReadinessHighRiskPendingCount,
    resolveSyncTaskStatus,
    isActiveSyncTask,
    getSyncTaskStatusClass,
    getSyncTaskStatusText,
    getSyncTaskModeText,
    getSyncTaskTimeValue,
    getSyncTaskProgressText,
    getSyncTaskMainText,
    getSyncTaskRuntimeSummary,
    getSyncTaskStageText,
    getSyncTaskRecordsText,
    getSyncTaskCheckpointText,
    getSyncTaskHeartbeatText,
    getSyncTaskRecoveryStrategyText,
    getSyncTaskRecoveryCheckpointTime,
    getSyncTaskBatchProgressText,
    getSyncTaskRecordsMetaText,
    getSyncTaskFailureText,
    getSyncTaskAuditText,
    analyzeDataSource,
    fetchLatestArtifactBundle,
    fetchArtifactBundleDetail,
    fetchArtifactBundleItems,
    fetchPhysicalAssets,
    fetchSchemaSnapshots,

    // 变更
    fetchChanges,
    fetchSourceChangePolicy,
    saveSourceChangePolicy,
    fetchManagedRows,
    updateManagedRow,
    applyManagedBatch,
    fetchChange,
    createChangeProposal,
    handleChange,
    previewSourceChangeImpact,
    approveSourceChange,
    applySourceChange,
    rejectSourceChange,
    recheckSourceChange,

    // CDC
    fetchCDCTasks,
    createCDCTask,
    startCDCTask,
    pauseCDCTask,
    resumeCDCTask,
    stopCDCTask,
    deleteCDCTask,

    // 工具
    clearError,
    reset,

    // 业务域标签
    fetchProjectDomainTags,
    updateSourceDomainTags,
    setDomainTagFilter,
  }
})

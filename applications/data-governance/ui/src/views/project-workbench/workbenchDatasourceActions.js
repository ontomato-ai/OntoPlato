import { buildDataAccessExecutionPayload, buildDatasourceHarnessPayload } from '@/utils/dataAccessWorkbench'
import {
  buildDatasourceDeletionImpactLines,
  confirmDatasourceDelete,
  DATASOURCE_DELETE_IMPACTS,
  formatImpactBytes,
} from '@/utils/ontologyDeleteConfirm'
import {
  createDeferredPreviewState,
  getUploadedFilePreviewPayload,
} from './filePreviewLifecycle'
import { formatUploadFailureNames } from './uploadQueueProgress.js'
import { t } from '@/i18n'
import { requestFileIntakePlan } from '@/utils/fileIntakePlanBus.js'


function readValue(value) {
  return value && typeof value === 'object' && 'value' in value ? value.value : value
}

function writeRef(target, value) {
  if (target && typeof target === 'object' && 'value' in target) target.value = value
}

export function createWorkbenchDatasourceActions(context = {}) {
  const {
    api,
    aiRuntimeStore,
    dataAccessStore,
    message,
    projectId,
    activeRailTab,
    aiCollapsed,
    creatingDatasource,
    templateCheckLoading,
    templateCheckResults,
    datasourceModalMode,
    editingDatasource,
    rightPanelMode,
    selectedTreeKey,
    selectedTreeNode,
    selectedWorkbenchResource,
    showDatasourceModal,
    showFileDatasourceUploadModal,
    treeGroups,
    createConversation,
    loadWorkbenchResources,
    openAiConversationPanel,
    openRightContextPanel,
    resolveTreeSlotNode = node => node,
    // 文件接入确定性流水线入口（Phase 2）：上传文件后优先走固定步骤流水线，
    // 未注入该钩子的调用方保持原有的 Harness 分析路径
    startFileOnboarding = null,
    // 知识提取确定性流水线入口（Phase 3）：文档类文件走知识提取任务，
    // 未注入该钩子的调用方保持原有的 Harness 知识提取路径
    startKnowledgeExtractionPipeline = null,
    // 在线数据来源结构读取进度弹框入口：新建关系型数据来源后打开进度跟踪，
    // 解析完成后由调用方刷新左侧数据来源树
    openStructureRecognitionProgress = null,
    // 模板化接入：打开文件接入分步进度弹框展示后台导入 job
    openTemplateIngestProgress = null,
    // 上传进度：上传文件弹框据此显示「第几个文件 / 百分比 / 已传字节」。
    // 没有这个 ref 的调用方（其它入口）只是看不到进度条，功能不受影响。
    fileUploadProgress = null,
  } = context

  // 上传进度写入唯一入口：把文件在队列里的位置、当前文件进度、累计进度一起写进 ref，
  // 弹框直接渲染，避免在弹框里再算一遍队列状态。
  // 2026-10-14：改成**合并**语义——文件级进度回调与队列级上下文（items/completedUids/failed）
  // 各自补自己的字段，先写的不会被后写的整块覆盖（弹框据此算总体进度）。
  function publishUploadProgress(patch) {
    if (!fileUploadProgress || typeof fileUploadProgress !== 'object' || !('value' in fileUploadProgress)) return
    if (!patch) {
      fileUploadProgress.value = null
      return
    }
    const previous = fileUploadProgress.value && typeof fileUploadProgress.value === 'object'
      ? fileUploadProgress.value
      : {}
    fileUploadProgress.value = { ...previous, ...patch, updatedAt: Date.now() }
  }

  function fileProgressReporter({ uid, name, size, index, total, completedUids = null }) {
    const doneList = () => (typeof completedUids === 'function' ? completedUids() : (completedUids || []))
    return (event = {}) => {
      const loaded = Number(event.loaded || 0)
      const totalBytes = Number(event.total || size || 0)
      const percent = Number.isFinite(event.percent)
        ? Math.max(0, Math.min(100, Math.round(event.percent)))
        : (totalBytes > 0 ? Math.round((loaded / totalBytes) * 100) : 0)
      publishUploadProgress({
        uid,
        fileName: event.fileName || name,
        index,
        total,
        loaded,
        totalBytes,
        percent,
        chunked: Boolean(event.chunked),
        completedUids: doneList(),
        status: 'uploading',
      })
    }
  }

  function projectIdValue() {
    return readValue(projectId)
  }

  // Native GeWu does not mount the optional progress modal. Watch the
  // lightweight status endpoint here so the source tree refreshes when the
  // queued structure snapshot becomes available, without a page reload.
  const structureRecognitionPolls = new Map()
  function watchStructureRecognition(sourceId) {
    if (!sourceId || typeof api?.dataAccess?.getStructureRecognitionStatus !== 'function') return
    const previous = structureRecognitionPolls.get(sourceId)
    if (previous) clearTimeout(previous.timer)
    const state = { active: true, timer: null }
    structureRecognitionPolls.set(sourceId, state)
    const check = async (attempt = 0) => {
      if (!state.active) return
      let data = {}
      try {
        const response = await api.dataAccess.getStructureRecognitionStatus(sourceId, projectIdValue())
        data = response?.data || response || {}
      } catch {
        // Transient polling failures keep the current source list usable.
      }
      if (!state.active) return
      const stage = String(data.stage || '')
      const finished = stage
        ? stage === 'completed' || stage === 'failed'
        : data.ingestion_status === 'schema_recognized' || ['connected', 'connection_failed'].includes(data.status)
      if (finished || attempt >= 120) {
        state.active = false
        structureRecognitionPolls.delete(sourceId)
        try { await loadWorkbenchResources() } catch {}
        return
      }
      state.timer = setTimeout(() => void check(attempt + 1), 1500)
    }
    state.timer = setTimeout(() => void check(), 300)
  }

  function currentTreeGroups() {
    return readValue(treeGroups) || treeGroups || {}
  }

  function prepareDatasourceTaskPayload(taskLabel, sourceId, options = {}) {
    const source = findDatasourceNodeById(sourceId)
    if (!source?.rawSource) {
      message.warning(t('请先选择一个数据来源'))
      return null
    }
    const payload = options.action === 'ai_recognize_schema'
      ? buildDataAccessExecutionPayload(source.rawSource, projectIdValue())
      : buildDatasourceHarnessPayload(source.rawSource, projectIdValue(), options)
    if (options.action === 'ai_recognize_schema') {
      payload.executionContext = {
        ...(payload.executionContext || {}),
        source: options.source || payload.executionContext?.source,
        requested_capability: options.requestedCapability || payload.executionContext?.requested_capability,
      }
      payload.instruction = options.instruction || payload.instruction
    }
    payload.actionLabel = options.actionLabel || payload.actionLabel || taskLabel
    return payload
  }

  function revealAiWorkbench() {
    if (typeof openAiConversationPanel === 'function') {
      openAiConversationPanel()
    } else {
      writeRef(rightPanelMode, 'ai')
      writeRef(aiCollapsed, false)
    }
  }

  async function openAiWorkbenchForDatasourceTask(taskLabel, sourceId, options = {}) {
    const payload = prepareDatasourceTaskPayload(taskLabel, sourceId, options)
    if (!payload) return null
    revealAiWorkbench()
    return aiRuntimeStore.triggerExecution(payload)
  }

  function prefillAiWorkbenchForDatasourceTask(taskLabel, sourceId, options = {}) {
    const payload = prepareDatasourceTaskPayload(taskLabel, sourceId, options)
    if (!payload) return null
    revealAiWorkbench()
    aiRuntimeStore.prefillWorkbenchInput(payload.instruction, {
      ...(payload.executionContext || {}),
      action: payload.action,
      action_label: payload.actionLabel,
      params: payload.params || {},
    })
    return payload
  }

  function collectDataSources(nodes = [], result = []) {
    for (const node of nodes || []) {
      if (String(node.kind || '').includes('数据来源')) result.push(node)
      if (node.children?.length) collectDataSources(node.children, result)
    }
    return result
  }

  function findDatasourceNodeById(sourceId) {
    if (!sourceId) return null
    return collectDataSources(currentTreeGroups().data || []).find(node => Number(node.datasourceId) === Number(sourceId)) || null
  }

  function openCreateDatasourceModal() {
    writeRef(datasourceModalMode, 'create')
    writeRef(editingDatasource, null)
    writeRef(showDatasourceModal, true)
    // Refresh the registry when the modal opens so a cold workbench or a
    // recovered session cannot show the generic API without its providers.
    void dataAccessStore?.fetchConnectors?.(projectIdValue())
  }

  function openFileDatasourceUploadModal() {
    writeRef(showFileDatasourceUploadModal, true)
  }

  async function handleCreateDatasource(form = {}) {
    const name = String(form.name || '').trim()
    const type = form.type || 'mysql'
    writeRef(creatingDatasource, true)
    try {
      let result = null
      const payload = form.datasourcePayload || {
        name,
        type,
        description: '',
        tags: [],
        host: form.host,
        port: form.port,
        database: form.database,
        schema: form.schema,
        username: form.username,
        user: form.username,
        password: form.password,
        config: {
          host: form.host,
          port: form.port,
          database: form.database,
          schema: form.schema,
          username: form.username,
          user: form.username,
          password: form.password,
          manual_parse: true,
        },
      }
      result = await dataAccessStore.createDataSource(projectIdValue(), payload)
      const sourceId = result?.datasource?.id || result?.source?.id || result?.id
      const resourceIds = Array.isArray(form.resourceIds) && form.resourceIds.length
        ? form.resourceIds
        : (form.resourceId ? [form.resourceId] : [])
      const intakeOutcome = result?.datasource?.api_intake_outcome
      if (!intakeOutcome && sourceId && resourceIds.length && api?.dataAccess?.createApiSourceBinding) {
        for (const resourceId of resourceIds) {
          await api.dataAccess.createApiSourceBinding({
            project_id: projectIdValue(),
            datasource_id: sourceId,
            connector_key: 'http_api',
            provider_key: form.providerKey,
            provider_version: form.providerVersion || '1.0.0',
            remote_resource_id: resourceId,
            resource_name: (form.resourceNames && form.resourceNames[resourceId]) || form.resourceName || resourceId,
          })
        }
      }
      await loadWorkbenchResources()
      writeRef(activeRailTab, 'data')
      writeRef(selectedWorkbenchResource, null)
      writeRef(selectedTreeKey, sourceId ? `source-${sourceId}` : (currentTreeGroups().data?.[0]?.key || ''))
      openRightContextPanel('detail')
      writeRef(showDatasourceModal, false)
      writeRef(editingDatasource, null)
      writeRef(datasourceModalMode, 'create')
      message.success(t(intakeOutcome === 'reused' ? '已复用现有数据来源' : intakeOutcome === 'extended' ? '已向现有数据来源补登所选表' : '数据来源已创建'))
      // API bindings already persist the selected resource Schema and its
      // controlled sample deterministically. AI is reserved for optional
      // semantic enrichment and must not gate basic source readiness.
      // 关系型/在线连接器：结构来自 DDL，直接后台确定性读取（DDL + 受控采样），
      // 不再拉起 Harness AI 结构识别；Harness 仅保留为可选的语义补充通道
      if (!['http_api', 'api_source'].includes(String(type).toLowerCase())) {
        try {
          await api.dataAccess.recognizeConnectionStructure(sourceId, projectIdValue())
          message.success(t('数据来源已创建，正在后台读取表结构（DDL + 受控采样）'))
          if (typeof openStructureRecognitionProgress === 'function') {
            openStructureRecognitionProgress({ datasourceId: sourceId, datasourceName: name })
          }
          watchStructureRecognition(sourceId)
        } catch (error) {
          console.error('Failed to start deterministic structure recognition:', error)
          message.error(t('数据来源已创建，但结构读取任务启动失败'))
        }
      }
    } catch (error) {
      console.error('Failed to create workbench datasource:', error)
      message.error(error?.message || t('数据来源创建失败'))
    } finally {
      writeRef(creatingDatasource, false)
    }
  }

  // 2026-09-13：接入链路不再有「AI 语义识别」开关（后台调模型在内网是黑盒）。
  // 文件上传只做确定性结构识别；语义增强走数据来源菜单「语义识别」→ Harness。
  async function handleUploadFileDatasources(items = [], documentMode = '', autoQualityAssess = true) {
    const uploadItems = Array.from(items || []).filter(item => item?.file)
    if (!uploadItems.length) {
      message.warning(t('请先选择要上传的文件'))
      return
    }
    // 0 字节空文件不上传（2026-10-14）：平台侧读到 0 字节只会回一句「上传文件不能为空」，
    // 用户既不知道是哪个文件、也看不到后面还有多少没传——这里提前挑出来明确告知。
    const zeroByteItems = uploadItems.filter(item => !(Number(item.file?.size) > 0))
    const uploadableItems = uploadItems.filter(item => Number(item.file?.size) > 0)
    const queueItems = uploadItems.map(item => ({
      uid: item.uid || '',
      name: item.file?.name || '',
      size: Number(item.file?.size) || 0,
    }))
    const failedUploads = zeroByteItems.map(item => ({
      uid: item.uid || '',
      name: item.file?.name || '',
      error: t('文件是 0 字节（空文件），已跳过'),
    }))
    if (failedUploads.length) {
      message.warning(t('已跳过 {0} 个 0 字节空文件：{1}', [
        failedUploads.length,
        formatUploadFailureNames(failedUploads),
      ]))
    }
    if (!uploadableItems.length) {
      publishUploadProgress({
        items: queueItems,
        total: uploadItems.length,
        completedUids: [],
        failed: failedUploads,
        status: 'failed',
      })
      return
    }
    writeRef(creatingDatasource, true)
    const uploadedResults = []
    const uploadedUids = []
    // 队列级上下文：每个文件开传前发布一次，弹框据此显示「已完成 X/Y（失败 Z）」的总体进度
    const publishQueueState = (patch = {}) => publishUploadProgress({
      items: queueItems,
      total: uploadItems.length,
      completedUids: [...uploadedUids],
      failed: [...failedUploads],
      index: Number(patch.index) || 0,
      ...patch,
    })
    try {
      for (const item of uploadableItems) {
        const file = item.file
        const index = uploadItems.indexOf(item)
        const reporter = fileProgressReporter({
          uid: item.uid || '',
          name: file?.name || '',
          size: file?.size || 0,
          index: index + 1,
          total: uploadItems.length,
          completedUids: () => [...uploadedUids],
        })
        publishQueueState({ index: index + 1, uid: item.uid || '', fileName: file?.name || '' })
        reporter({ loaded: 0, total: file?.size || 0, percent: 0 })
        let result = null
        // 单文件失败不再中断整批（2026-10-14）：记录失败原因、继续传后面的文件，
        // 最后统一汇总——之前一个坏文件会让整批停住，用户只看到一条没有文件名的报错。
        try {
          if (item.kind === 'document') {
            // 文档去向三选一（默认只归档）：上传即归档到「知识资产 → 文档资料」，
            // 是否要知识提取、是否要抽成数据表由用户在选择器里定；没有选择就不替用户开工。
            if (item.documentMode === 'datasource') {
              result = await uploadDocumentForDatasourceExtraction(file, { onProgress: reporter })
            } else if (item.documentMode === 'knowledge') {
              result = await uploadDocumentForModeling(file, { onProgress: reporter })
            } else {
              result = await uploadDocumentForArchive(file, { onProgress: reporter })
            }
          } else {
            result = await uploadStructuredFileDatasource(file, { onProgress: reporter })
          }
        } catch (error) {
          const reason = error?.response?.data?.message || error?.response?.data?.detail || error?.message || t('上传失败')
          failedUploads.push({ uid: item.uid || '', name: file?.name || '', error: String(reason) })
          console.error('Failed to upload file:', file?.name, error)
          publishQueueState({ index: index + 1, uid: item.uid || '', fileName: file?.name || '' })
          continue
        }
        if (item.uid) uploadedUids.push(item.uid)
        publishQueueState({
          index: index + 1,
          uid: item.uid || '',
          fileName: file?.name || '',
          loaded: Number(file?.size || 0),
          totalBytes: Number(file?.size || 0),
          percent: 100,
          status: 'uploaded',
        })
        uploadedResults.push(normalizeUploadedFileDatasourceResult(result, file, item))
        if (result?.kind === 'structured') {
          const uploadPayload = result?.uploadResult?.data || result?.uploadResult || {}
          if (uploadPayload.file_id) {
            requestFileIntakePlan({
              fileId: uploadPayload.file_id,
              projectId: projectIdValue(),
              entry: 'data_source',
              fileName: uploadPayload.file_name || file?.name,
              initialPlan: uploadPayload.intake_plan || null,
            })
          }
        }
      }
      if (!uploadedResults.length) {
        publishUploadProgress({
          items: queueItems,
          total: uploadItems.length,
          completedUids: [...uploadedUids],
          failed: failedUploads,
          status: 'failed',
        })
        message.error(t('全部 {0} 个文件上传失败：{1}', [
          failedUploads.length,
          formatUploadFailureNames(failedUploads),
        ]))
        return
      }
      if (failedUploads.length) {
        message.warning(t('已上传 {0} 个文件，{1} 个失败：{2}', [
          uploadedResults.length,
          failedUploads.length,
          formatUploadFailureNames(failedUploads),
        ]))
      }
      writeRef(activeRailTab, 'data')
      writeRef(showFileDatasourceUploadModal, false)
      const archivedOnly = !uploadedResults.some(item => item?.kind !== 'document' || (item?.document_mode && item.document_mode !== 'archive'))
      if (archivedOnly) {
        // 只归档没有后续任务，不能提示"已提交处理任务"（那是另一条路的话术）
        message.success(
          uploadedResults.length === 1
            ? t('文件已归档到「知识资产 → 文档资料」，未启动提取任务')
            : t('已归档 {0} 个文件到「知识资产 → 文档资料」，未启动提取任务', [uploadedResults.length]),
        )
      } else if (uploadedResults.length === 1) {
        message.success(t('文件已上传，已按类型提交处理任务'))
      } else {
        message.success(t('已上传 {0} 个文件，已按类型提交处理任务', [uploadedResults.length]))
      }
      // 同一入口按类型分道：
      // - 数据类文件（excel/csv/json/parquet/tsv）→ 文件接入确定性流水线
      // - 文档类文件（提取知识）→ 知识提取流水线（任务已由上传步骤创建）
      // - 文档类文件（抽取成数据来源）→ AI 工作台 unstructured_document_extraction 闭环
      // - 文档类文件（只归档）→ 只登记到「知识资产 → 文档资料」，不启动任何后续任务
      // - 未注入对应入口时该类别保持原有 Harness 路径
      const structuredResults = uploadedResults.filter(item => item?.datasource_id && item?.kind !== 'document')
      // 文档知识资产不再预建 job（入口只登记来源 + 建 Harness 会话），
      // 因此这里不能再用 knowledge_job_id 作为「是不是知识提取文档」的判据。
      const documentResults = uploadedResults.filter(item => item?.kind === 'document' && item?.document_mode === 'knowledge')
      const datasourceExtractionResults = uploadedResults.filter(item => item?.kind === 'document' && item?.document_mode === 'datasource')
      const archivedDocumentResults = uploadedResults.filter(item => item?.kind === 'document' && item?.document_mode === 'archive')
      // 先启动接入任务并立即打开进度弹框，避免用户在上传完成后还要等预览解析
      // （全量工作簿解析，几秒到十几秒）结束才看到弹框、误以为卡住。
      if (structuredResults.length) {
        if (typeof startFileOnboarding === 'function') {
          try {
            await startFileOnboarding(structuredResults, { auto_quality_assess: autoQualityAssess !== false })
          } catch (error) {
            console.error('Failed to start file onboarding pipeline:', error)
            message.error(t('文件已上传，但接入任务启动失败'))
          }
        } else {
          void startUploadedFilesHarnessAnalysis(structuredResults).catch(error => {
            console.error('Failed to start uploaded files AI analysis:', error)
            message.error(t('文件已上传，但 AI 处理任务启动失败'))
          })
        }
      }
      // 预览解析也会持久化数据来源元数据（schema_preview）；放在接入任务创建之后再
      // 串行刷新，保持与任务创建一致的 data_sources/projects 加锁顺序，且不阻塞
      // 弹框展示。刷新失败不阻断确定性接入任务。
      try {
        await refreshUploadedFilePreviews(uploadedResults)
      } catch (error) {
        console.error('Failed to refresh uploaded file previews:', error)
      }
      if (documentResults.length) {
        if (typeof startKnowledgeExtractionPipeline === 'function') {
          try {
            await startKnowledgeExtractionPipeline(documentResults)
          } catch (error) {
            console.error('Failed to start knowledge extraction pipeline:', error)
            message.error(t('文档已上传，但知识提取任务启动失败'))
          }
        } else {
          void startUploadedFilesHarnessAnalysis(documentResults).catch(error => {
            console.error('Failed to start document AI analysis:', error)
            message.error(t('文档已上传，但 AI 处理任务启动失败'))
          })
        }
      }
      if (datasourceExtractionResults.length) {
        void startUnstructuredDocumentExtraction(datasourceExtractionResults).catch(error => {
          console.error('Failed to start unstructured document extraction:', error)
          message.error(t('文档已上传，但抽取成数据来源任务启动失败'))
        })
      }
      if (!structuredResults.length && !documentResults.length && !datasourceExtractionResults.length && !archivedDocumentResults.length) {
        void startUploadedFilesHarnessAnalysis(uploadedResults).catch(error => {
          console.error('Failed to start uploaded files AI analysis:', error)
          message.error(t('文件已上传，但 AI 处理任务启动失败'))
        })
      }
      void refreshUploadedDatasourceCatalog(uploadedResults).catch(error => {
        console.error('Failed to refresh uploaded datasource catalog:', error)
        message.warning(t('文件已上传，数据来源目录仍在后台整理，可稍后手动刷新'))
      })
    } catch (error) {
      console.error('Failed to upload workbench files:', error)
      publishUploadProgress({
        ...(readValue(fileUploadProgress) || {}),
        status: 'failed',
        percent: Number(readValue(fileUploadProgress)?.percent || 0),
      })
      message.error(error?.message || t('文件上传处理失败'))
    } finally {
      writeRef(creatingDatasource, false)
      // 弹框已关闭时清掉进度，避免下次打开还挂着上一次的进度条
      if (!readValue(showFileDatasourceUploadModal)) publishUploadProgress(null)
    }
  }

  async function refreshUploadedDatasourceCatalog(uploadedResults = []) {
    const datasourceIds = [...new Set(
      uploadedResults.map(item => Number(item?.datasource_id)).filter(Boolean),
    )]
    if (!datasourceIds.length) {
      await loadWorkbenchResources()
      return null
    }

    const task = await dataAccessStore.reconcileDataSourceCatalog(projectIdValue(), datasourceIds)
    const taskId = String(task?.task_id || '').trim()
    await loadWorkbenchResources()
    if (!taskId) return task

    const pollDelays = [1000, 2000, 3000, 5000, 8000, 13000, 21000, 34000]
    for (const delay of pollDelays) {
      await new Promise(resolve => setTimeout(resolve, delay))
      const status = await dataAccessStore.getDataSourceCatalogTaskStatus(projectIdValue(), taskId)
      const state = String(status?.status || '').toUpperCase()
      if (state === 'SUCCESS') {
        await loadWorkbenchResources()
        return status
      }
      if (state === 'FAILURE' || state === 'REVOKED') {
        throw new Error(status?.error || t('数据来源目录整理失败'))
      }
    }

    await loadWorkbenchResources()
    return task
  }

  async function uploadStructuredFileDatasource(file, options = {}) {
    const uploadResult = await dataAccessStore.uploadSourceFile(projectIdValue(), file, {
      onProgress: options.onProgress,
    })
    const filePath = uploadResult.file_path
      || uploadResult.data?.file_path
      || uploadResult.file?.file_path
      || uploadResult.object_key
      || uploadResult.data?.object_key
      || uploadResult.file?.object_key
      || uploadResult.path
      || uploadResult.data?.path
    if (!filePath) throw new Error(t('文件 {0} 上传后缺少文件路径', [file.name]))
    const parsePayload = {
      name: file.name?.replace(/\.[^.]+$/, '') || file.name,
      type: detectStructuredFileType(file),
      file_path: filePath,
      object_key: filePath,
      original_filename: file.name,
      file_name: file.name,
      manual_parse: true,
      delimiter: String(file.name || '').toLowerCase().endsWith('.tsv') ? '\t' : ',',
    }
    const supportsQuickPreview = ['excel', 'csv'].includes(parsePayload.type)
    const initialDatasource = await createInitialFileDatasource({
      name: parsePayload.name,
      type: parsePayload.type,
      file,
      filePath,
      fileId: uploadResult.file_id || uploadResult.data?.file_id,
      parseResult: null,
      kind: 'structured',
      parseMode: options.parseMode || null,
      templateLayout: options.templateLayout || null,
    })
    return {
      kind: 'structured',
      file,
      uploadResult,
      parsePayload,
      datasource_id: initialDatasource?.id,
      datasource: initialDatasource,
      file_path: filePath,
      object_key: filePath,
      file_name: file.name,
      datasource_name: parsePayload.name,
      datasource_type: parsePayload.type,
      supports_quick_preview: supportsQuickPreview,
    }
  }

  async function refreshUploadedFilePreviews(uploadedResults = []) {
    const previewItems = uploadedResults.filter(item => item?.supports_quick_preview && item?.datasource_id)
    if (!previewItems.length) return []

    const settled = await Promise.allSettled(previewItems.map(async item => {
      const previewPayload = getUploadedFilePreviewPayload(item)
      if (!previewPayload) {
        console.error('Skipping uploaded datasource preview without a request payload:', item.datasource_id)
        await updateInitialFileDatasourceParseState(item.datasource_id, createDeferredPreviewState())
        return null
      }
      try {
        const parseResult = await dataAccessStore.parseUploadedSourceFile(
          projectIdValue(),
          previewPayload,
        )
        await updateInitialFileDatasourceParseState(item.datasource_id, {
          file_parse_status: 'completed',
          file_parse_error: null,
          schema_preview: parseResult?.schema || null,
          layout_summary: parseResult?.layout_summary || null,
          sheet_names: parseResult?.sheet_names || [],
        })
        return parseResult
      } catch (error) {
        console.error('Failed to parse uploaded datasource preview:', error)
        try {
          await updateInitialFileDatasourceParseState(item.datasource_id, createDeferredPreviewState())
        } catch (updateError) {
          console.error('Failed to persist datasource parse failure:', updateError)
        }
        return null
      }
    }))
    await loadWorkbenchResources()
    return settled
  }

  async function uploadDocumentForModeling(file, options = {}) {
    if (!api?.files?.upload || !api?.knowledge?.createExtractionJob) {
      throw new Error(t('当前环境缺少文档上传或知识提取接口'))
    }
    const response = await api.files.upload(projectIdValue(), file, {
      module: 'knowledge_extraction',
      entity_type: 'knowledge_extraction_task',
      onProgress: options.onProgress,
    })
    const data = response.data || response
    if (data?.file_id) {
      requestFileIntakePlan({
        fileId: data.file_id,
        projectId: projectIdValue(),
        entry: 'knowledge_asset',
        fileName: data.file_name || file.name,
        initialPlan: data.intake_plan || null,
      })
    }
    const extraction = await api.knowledge.createExtractionJob({
      project_id: projectIdValue(),
      source_kind: 'document',
      source_name: data.file_name || file.name,
      options: {
        file_id: data.file_id,
        file_name: data.file_name || file.name,
        file_path: data.file_path,
        file_type: data.file_type || file.type,
        source_kind: 'document',
      },
    })
    return {
      kind: 'document',
      file,
      uploadResult: data,
      extraction,
      datasource_id: null,
      datasource: null,
      file_id: data.file_id,
      file_path: data.file_path,
      object_key: data.file_path,
      file_name: data.file_name || file.name,
      file_type: data.file_type || file.type,
      datasource_name: '',
      datasource_type: '',
      knowledge_job_id: extraction?.data?.job_id || extraction?.job_id || extraction?.data?.id || extraction?.id,
      knowledge_source_id: extraction?.data?.source_id || extraction?.source_id || null,
      // 任务创建时桥接的 AI 会话：兜底「在 AI 对话框补充/修正」直接打开该会话
      knowledge_conversation_id: (
        extraction?.data?.conversation_id
        || extraction?.conversation_id
        || extraction?.data?.workbench_target?.conversation_id
        || null
      ),
      // 入口返回的执行上下文（含 instruction / knowledge_source_ids / file_ids）：
      // 消费方要靠它把「提取请求」作为首条消息发给 Harness，否则会话永远是空会话。
      knowledge_execution_context: (
        extraction?.data?.execution_context
        || extraction?.execution_context
        || extraction?.data?.workbench_target?.execution_context
        || null
      ),
    }
  }

  async function uploadDocumentForArchive(file, options = {}) {
    // 文档「只归档」：只登记文件（→「知识资产 → 文档资料」），不建知识提取任务、
    // 不启动抽取成数据来源、不建 Harness 会话。用户之后可以随时再做提取。
    if (!api?.files?.upload) {
      throw new Error(t('当前环境缺少文档上传接口'))
    }
    const response = await api.files.upload(projectIdValue(), file, {
      module: 'knowledge_extraction',
      entity_type: 'knowledge_extraction_task',
      onProgress: options.onProgress,
    })
    const data = response.data || response
    if (data?.file_id) {
      requestFileIntakePlan({
        fileId: data.file_id,
        projectId: projectIdValue(),
        entry: 'knowledge_asset',
        fileName: data.file_name || file.name,
        initialPlan: data.intake_plan || null,
      })
    }
    return {
      kind: 'document',
      file,
      uploadResult: data,
      extraction: null,
      datasource_id: null,
      datasource: null,
      file_id: data.file_id,
      file_path: data.file_path,
      object_key: data.file_path,
      file_name: data.file_name || file.name,
      file_type: data.file_type || file.type,
      document_mode: 'archive',
    }
  }

  async function uploadDocumentForDatasourceExtraction(file, options = {}) {
    // 文档「抽取成数据来源」：只上传登记文件，不预创建知识提取 job；
    // 由 AI 工作台（task_family=unstructured_document_extraction）执行
    // 两轮闭环抽取并 create_staging 写入真实 staging 数据来源。
    if (!api?.files?.upload) {
      throw new Error(t('当前环境缺少文档上传接口'))
    }
    const response = await api.files.upload(projectIdValue(), file, {
      module: 'knowledge_extraction',
      entity_type: 'knowledge_extraction_task',
      onProgress: options.onProgress,
    })
    const data = response.data || response
    if (data?.file_id) {
      requestFileIntakePlan({
        fileId: data.file_id,
        projectId: projectIdValue(),
        entry: 'data_source',
        fileName: data.file_name || file.name,
        initialPlan: data.intake_plan || null,
      })
    }
    return {
      kind: 'document',
      document_mode: 'datasource',
      file,
      uploadResult: data,
      datasource_id: null,
      datasource: null,
      file_id: data.file_id,
      file_path: data.file_path,
      object_key: data.file_path,
      file_name: data.file_name || file.name,
      file_type: data.file_type || file.type,
      datasource_name: '',
      datasource_type: '',
      knowledge_job_id: null,
      knowledge_source_id: null,
    }
  }

  async function createInitialFileDatasource({ name, type, file, filePath, fileId, fileType, parseResult, kind, parseMode, templateLayout } = {}) {
    const payload = {
      name: name || file?.name?.replace(/\.[^.]+$/, '') || file?.name || '上传文件',
      type: type || detectStructuredFileType(file),
      description: parseMode === 'template'
        ? t('由工作台模板化 Excel 上传创建，确定性解析入库')
        : t('由工作台文件上传创建，等待 AI 接入识别'),
      tags: [],
      config: {
        file_path: filePath,
        object_key: filePath,
        file_id: fileId || null,
        file_name: file?.name || name,
        original_filename: file?.name || name,
        file_type: fileType || file?.type || '',
        upload_source: 'project_workbench.file_datasource_upload',
        ingestion_status: parseMode === 'template' ? 'template_pending' : 'pending_ai_analysis',
        parse_mode: parseMode || 'harness',
        // 模板表头类型：用户在模板导入里显式选择，后台校验/解析都按它取表头行
        template_layout: templateLayout || null,
        file_parse_status: parseResult ? 'completed' : (['excel', 'csv'].includes(type) ? 'pending' : 'deferred_to_ai'),
        file_parse_error: null,
        manual_parse: true,
        is_jsonl: type === 'json' && String(file?.name || '').toLowerCase().endsWith('.jsonl'),
        schema_preview: parseResult?.schema || null,
        layout_summary: parseResult?.layout_summary || null,
        sheet_names: parseResult?.sheet_names || [],
        document_metadata: kind === 'document'
          ? {
              file_name: file?.name || name,
              parse_status: 'uploaded',
              knowledge_status: 'pending',
              modeling_status: 'pending_ai_analysis',
            }
          : undefined,
      },
    }
    const created = await dataAccessStore.createDataSource(projectIdValue(), payload)
    return created?.datasource || created?.source || created?.data || created || null
  }

  async function updateInitialFileDatasourceParseState(datasourceId, config = {}) {
    if (!datasourceId) return null
    return dataAccessStore.updateDataSource(
      datasourceId,
      { config },
      projectIdValue(),
    )
  }

  function normalizeUploadedFileDatasourceResult(result = {}, file = {}, item = {}) {
    const data = result?.data || result || {}
    const extraction = data.extraction?.data || data.extraction || {}
    const parseResult = data.parseResult?.data || data.parseResult || {}
    const uploadResult = data.uploadResult?.data || data.uploadResult || {}
    const fileName = data.file_name || uploadResult.file_name || uploadResult.filename || file.name || item.name || '上传文件'
    const filePath = data.file_path
      || data.object_key
      || uploadResult.file_path
      || uploadResult.object_key
      || parseResult.file_path
      || data.parsePayload?.file_path
    const datasource = data.datasource || data.source || parseResult.datasource || parseResult.source || {}
    const datasourceId = data.datasource_id || datasource.id || datasource.datasource_id || extraction.datasource_id
    const kind = data.kind || item.kind || 'structured'
    const datasourceType = kind === 'document'
      ? 'knowledge_document'
      : (data.datasource_type || datasource.type || data.parsePayload?.type || detectStructuredFileType(file))
    return {
      kind,
      file_name: fileName,
      original_filename: file.name || fileName,
      file_type: data.file_type || uploadResult.file_type || file.type || '',
      file_id: data.file_id || uploadResult.file_id || extraction.file_id || null,
      file_path: filePath,
      object_key: filePath,
      datasource_id: datasourceId || null,
      datasource_name: data.datasource_name || datasource.name || fileName.replace(/\.[^.]+$/, ''),
      datasource_type: datasourceType,
      supports_quick_preview: ['excel', 'csv'].includes(datasourceType),
      parse_payload: data.parse_payload || data.parsePayload || null,
      knowledge_job_id: data.knowledge_job_id || extraction.job_id || extraction.id || null,
      knowledge_source_id: data.knowledge_source_id || extraction.source_id || null,
      // 文档任务要靠这个会话 id 切到 AI 工作台（startKnowledgeExtractionPipelineForUploads）。
      // 归一化时丢掉它，消费方就只能 early-return：表现为「上传文档后没有新建会话，
      // 只在顶栏留下一个知识提取后台任务」。
      knowledge_conversation_id: data.knowledge_conversation_id
        || extraction.conversation_id
        || extraction.workbench_target?.conversation_id
        || null,
      knowledge_execution_context: data.knowledge_execution_context
        || extraction.execution_context
        || extraction.workbench_target?.execution_context
        || null,
      document_mode: item.documentMode || data.document_mode || 'knowledge',
      parse_error: data.parse_error || null,
      parse_result: parseResult.parse_result || parseResult,
      schema: parseResult.schema || null,
      layout_summary: parseResult.layout_summary || null,
      sheet_names: parseResult.sheet_names || [],
    }
  }

  async function startUploadedFilesHarnessAnalysis(rawUploadedResults = []) {
    const readyFiles = rawUploadedResults.filter(item => item?.file_path || item?.file_id || item?.datasource_id)
    if (!readyFiles.length || !aiRuntimeStore?.triggerExecution) return null
    if (typeof openAiConversationPanel === 'function') {
      openAiConversationPanel()
    } else {
      writeRef(rightPanelMode, 'ai')
      writeRef(aiCollapsed, false)
    }
    const datasourceIds = readyFiles.map(item => item.datasource_id).filter(Boolean)
    const singleDatasourceId = readyFiles.length === 1 ? readyFiles[0]?.datasource_id || null : null
    const fileNames = readyFiles.map(item => item.file_name).filter(Boolean)
    const uploadedResults = readyFiles.map(compactUploadedFileReference)
    const actionLabel = readyFiles.length > 1 ? t('AI 接入并识别上传文件') : t('AI 接入并识别上传文件')
    // 批次含文档时切换为文档抽取闭环任务族，结构化文件仍走普通接入路径；
    // 全部为结构化文件时保持 datasource_ingestion。
    const hasDocumentFiles = readyFiles.some(item => item?.kind === 'document')
    const taskFamily = hasDocumentFiles ? 'unstructured_document_extraction' : 'datasource_ingestion'
    return aiRuntimeStore.triggerExecution({
      module: 'data_access',
      action: 'ingest_uploaded_file_datasources',
      actionLabel,
      projectId: projectIdValue(),
      instruction: hasDocumentFiles
        ? buildUnstructuredDocumentExtractionInstruction()
        : buildUploadedFilesHarnessInstruction(),
      params: {
        action_label: actionLabel,
        uploaded_file_count: readyFiles.length,
        file_names: fileNames,
        datasource_id: singleDatasourceId,
        datasource_ids: datasourceIds,
        uploaded_file_datasources: uploadedResults,
      },
      executionContext: {
        source: 'project_workbench.file_datasource_upload',
        module: 'data_access',
        action: 'ingest_uploaded_file_datasources',
        project_id: projectIdValue(),
        uploaded_file_count: readyFiles.length,
        file_names: fileNames,
        datasource_id: singleDatasourceId,
        datasource_ids: datasourceIds,
        uploaded_file_datasources: uploadedResults,
        task_family: taskFamily,
        storage_policy: 'file_sources_persist_full_rows_database_sources_live_sample',
        expected_outcome: 'datasource_ready_knowledge_extraction_persisted_quality_optional',
      },
      files: uploadedResults.map(item => ({
        file_id: item.file_id,
        file_name: item.file_name,
        file_path: item.file_path,
        object_key: item.object_key,
        file_type: item.file_type,
        datasource_id: item.datasource_id,
      })),
      autoOpen: true,
    })
  }

  async function startUnstructuredDocumentExtraction(rawUploadedResults = []) {
    // 文档「抽取成数据来源」入口：预填 AI 工作台并接入
    // unstructured_document_extraction 契约（两轮闭环 → create_staging）。
    const readyFiles = rawUploadedResults.filter(item => item?.file_path || item?.file_id)
    if (!readyFiles.length || !aiRuntimeStore?.triggerExecution) return null
    if (typeof openAiConversationPanel === 'function') {
      openAiConversationPanel()
    } else {
      writeRef(rightPanelMode, 'ai')
      writeRef(aiCollapsed, false)
    }
    const fileNames = readyFiles.map(item => item.file_name).filter(Boolean)
    const uploadedResults = readyFiles.map(compactUploadedFileReference)
    return aiRuntimeStore.triggerExecution({
      module: 'data_access',
      action: 'ingest_uploaded_file_datasources',
      actionLabel: t('AI 将文档抽取成数据来源'),
      projectId: projectIdValue(),
      instruction: buildUnstructuredDocumentExtractionInstruction(),
      params: {
        action_label: t('AI 将文档抽取成数据来源'),
        uploaded_file_count: readyFiles.length,
        file_names: fileNames,
        uploaded_file_datasources: uploadedResults,
      },
      executionContext: {
        source: 'project_workbench.file_datasource_upload',
        module: 'data_access',
        action: 'ingest_uploaded_file_datasources',
        project_id: projectIdValue(),
        uploaded_file_count: readyFiles.length,
        file_names: fileNames,
        uploaded_file_datasources: uploadedResults,
        task_family: 'unstructured_document_extraction',
        storage_policy: 'file_sources_persist_full_rows_database_sources_live_sample',
        expected_outcome: 'datasource_ready_knowledge_extraction_persisted_quality_optional',
      },
      files: uploadedResults.map(item => ({
        file_id: item.file_id,
        file_name: item.file_name,
        file_path: item.file_path,
        object_key: item.object_key,
        file_type: item.file_type,
      })),
      autoOpen: true,
    })
  }

  function buildUnstructuredDocumentExtractionInstruction() {
    return t('处理本轮上传的文档并将其抽取成项目数据来源：先通读全部文档枚举候选线索（主体人员/组织、活动与职责、参与关系，标注出现位置），再结构化形成表和实例行；每行来源与引文必须逐字来自原文。完成后回读确认结果。')
  }

  async function startDatasourceHarnessAnalysis(sourceId, result = {}) {
    if (!sourceId || !aiRuntimeStore?.triggerExecution) return null
    const createdSource = result?.datasource || result?.source || result || {}
    const source = {
      ...createdSource,
      id: sourceId,
    }
    const actionLabel = t('AI 完成数据来源接入')
    const expectedOutcome = 'datasource_ready_knowledge_extraction_persisted_quality_optional'
    const payload = buildDatasourceHarnessPayload(source, projectIdValue(), {
      action: 'ingest_datasources',
      actionLabel,
      source: 'project_workbench.datasource_create',
      requestedCapability: 'ingest_datasource',
      instruction: t('处理新接入的数据来源并将结果写回当前项目；不创建本体、映射或发布配置。'),
      params: {
        task_family: 'datasource_ingestion',
        expected_outcome: expectedOutcome,
      },
    })
    payload.executionContext = {
      ...(payload.executionContext || {}),
      task_family: 'datasource_ingestion',
      expected_outcome: expectedOutcome,
    }
    revealAiWorkbench()
    return aiRuntimeStore.triggerExecution(payload)
  }

  function buildUploadedFilesHarnessInstruction() {
    return t('处理本轮上传文件并将结果写回当前项目；不创建本体、映射或发布配置。')
  }

  function compactUploadedFileReference(item = {}) {
    const compact = {}
    for (const key of [
      'kind',
      'file_id',
      'file_name',
      'original_filename',
      'file_type',
      'file_path',
      'object_key',
      'workspace_path',
      'read_path',
      'registration_path',
      'registration_file_path',
      'datasource_id',
      'datasource_name',
      'datasource_type',
      'knowledge_job_id',
      'knowledge_source_id',
      'parse_error',
    ]) {
      if (item?.[key] !== undefined && item?.[key] !== null && item?.[key] !== '') {
        compact[key] = item[key]
      }
    }
    return compact
  }

  async function handleUploadTemplateExcel(items = [], autoQualityAssess = false, templateLayout = null) {
    const uploadItems = Array.from(items || []).filter(item => item?.file)
    if (!uploadItems.length) {
      message.warning(t('请先选择要上传的模板 Excel 文件'))
      return
    }
    // 表头结构必须由用户声明：模板导入不再靠内容推断表头行，缺声明直接拦住而不是猜
    if (!templateLayout?.header_row || !templateLayout?.data_start_row) {
      message.warning(t('请先声明表头结构（字段名行 + 数据起始行）'))
      return
    }
    writeRef(creatingDatasource, true)
    try {
      const results = []
      const uploadedUids = []
      for (const [index, item] of uploadItems.entries()) {
        const reporter = fileProgressReporter({
          uid: item.uid || '',
          name: item.file?.name || '',
          size: item.file?.size || 0,
          index: index + 1,
          total: uploadItems.length,
          completedUids: () => [...uploadedUids],
        })
        reporter({ loaded: 0, total: item.file?.size || 0, percent: 0 })
        // 复用结构化文件上传：上传文件 + 创建数据来源（带模板模式标记 + 声明的表头结构）
        const result = await uploadStructuredFileDatasource(item.file, {
          parseMode: 'template',
          templateLayout,
          onProgress: reporter,
        })
        if (item.uid) uploadedUids.push(item.uid)
        publishUploadProgress({
          uid: item.uid || '',
          fileName: item.file?.name || '',
          index: index + 1,
          total: uploadItems.length,
          loaded: Number(item.file?.size || 0),
          totalBytes: Number(item.file?.size || 0),
          percent: 100,
          completedUids: [...uploadedUids],
          status: 'uploaded',
        })
        results.push(result)
      }

      // 对每个数据来源调用模板确定性接入（解析 + 写结构 + 行物化，无 AI）
      const ingestResults = []
      for (const result of results) {
        if (!result?.datasource_id) continue
        try {
          const ingest = await api.fileOnboarding.templateIngest({
            project_id: projectIdValue(),
            datasource_id: Number(result.datasource_id),
            template_layout: templateLayout,
          })
          ingestResults.push({ datasource_id: result.datasource_id, ingest })
        } catch (error) {
          console.error('Failed to template-ingest datasource:', result.datasource_id, error)
          ingestResults.push({
            datasource_id: result.datasource_id,
            error: error?.response?.data?.detail || error?.message || t('模板接入失败'),
          })
        }
      }

      const failed = ingestResults.filter(item => item?.error || ['failed', 'cancelled'].includes(item?.ingest?.job?.status))
      const completed = ingestResults.filter(item => item?.ingest?.job?.status === 'completed')
      writeRef(activeRailTab, 'data')
      writeRef(showFileDatasourceUploadModal, false)

      // 打开分步进度弹框展示后台导入 job（含格式校验步骤）
      const firstJob = ingestResults.find(item => item?.ingest?.job?.job_id)
      if (firstJob && typeof openTemplateIngestProgress === 'function') {
        openTemplateIngestProgress(
          firstJob.ingest.job.job_id,
          firstJob.datasource_id,
          firstJob.ingest.job.datasource_id ? t('数据来源 {0}', [firstJob.ingest.job.datasource_id]) : '',
        )
      } else {
        await loadWorkbenchResources()
      }

      if (failed.length) {
        message.warning(
          t('模板已上传，但 {0}/{1} 个数据来源接入失败，请检查模板格式后重试', [failed.length, ingestResults.length]),
        )
      } else if (completed.length === results.length) {
        message.success(t('已上传 {0} 个模板文件，接入已完成', [results.length]))
      } else {
        message.info(t('已上传 {0} 个模板文件，已提交接入任务，请查看任务进度', [results.length]))
      }
      return ingestResults
    } catch (error) {
      console.error('Failed to upload template excel:', error)
      publishUploadProgress({
        ...(readValue(fileUploadProgress) || {}),
        status: 'failed',
      })
      message.error(error?.message || t('模板文件上传处理失败'))
    } finally {
      writeRef(creatingDatasource, false)
      if (!readValue(showFileDatasourceUploadModal)) publishUploadProgress(null)
    }
  }

  async function handleCheckTemplateExcel(files = [], templateLayout = null) {
    const uploadFiles = Array.from(files || []).filter(Boolean)
    if (!uploadFiles.length) {
      message.warning(t('请先选择要检测的模板 Excel 文件'))
      return
    }
    if (!templateLayout?.header_row || !templateLayout?.data_start_row) {
      message.warning(t('请先声明表头结构（字段名行 + 数据起始行）'))
      return
    }
    writeRef(templateCheckLoading, true)
    try {
      const results = []
      for (const file of uploadFiles) {
        let entry = { fileName: file.name || '模板文件', datasourceId: null, result: null, error: null }
        try {
          const uploaded = await uploadStructuredFileDatasource(file, {
            parseMode: 'template',
            templateLayout,
          })
          entry.datasourceId = uploaded?.datasource_id || null
          const check = await api.fileOnboarding.templateCheck({
            project_id: projectIdValue(),
            datasource_id: Number(uploaded.datasource_id),
            template_layout: templateLayout,
          })
          entry.result = check
        } catch (error) {
          console.error('Failed to check template excel:', file.name, error)
          entry.error = error?.response?.data?.detail || error?.message || t('格式检测失败')
        }
        results.push(entry)
      }
      writeRef(templateCheckResults, results)
      return results
    } catch (error) {
      console.error('Failed to check template excel:', error)
      message.error(error?.message || t('模板格式检测失败'))
    } finally {
      writeRef(templateCheckLoading, false)
    }
  }

  async function handleImportTemplateExcel(items = [], autoQualityAssess = false, templateLayout = '') {
    const datasources = Array.from(items || []).filter(item => item?.datasource_id)
    if (!datasources.length) {
      message.warning(t('没有可导入的模板数据来源'))
      return
    }
    writeRef(creatingDatasource, true)
    try {
      const ingestResults = []
      for (const item of datasources) {
        try {
          const ingest = await api.fileOnboarding.templateIngest({
            project_id: projectIdValue(),
            datasource_id: Number(item.datasource_id),
            template_layout: templateLayout || undefined,
          })
          ingestResults.push({ datasource_id: item.datasource_id, ingest })
        } catch (error) {
          console.error('Failed to template-ingest datasource:', item.datasource_id, error)
          ingestResults.push({
            datasource_id: item.datasource_id,
            error: error?.response?.data?.detail || error?.message || t('模板接入失败'),
          })
        }
      }

      const failed = ingestResults.filter(item => item?.error)
      writeRef(activeRailTab, 'data')
      writeRef(showFileDatasourceUploadModal, false)
      writeRef(templateCheckResults, [])

      // 打开分步进度弹框，展示后台导入 job 的执行进度
      const firstJob = ingestResults.find(item => item?.ingest?.job?.job_id)
      if (firstJob && typeof openTemplateIngestProgress === 'function') {
        openTemplateIngestProgress(
          firstJob.ingest.job.job_id,
          firstJob.datasource_id,
          firstJob.ingest.job.datasource_id
            ? t('数据来源 {0}', [firstJob.ingest.job.datasource_id])
            : '',
        )
      } else {
        await loadWorkbenchResources()
      }

      if (failed.length) {
        message.warning(t('模板导入部分失败：{0}/{1} 个数据来源接入失败，请稍后重试', [failed.length, ingestResults.length]))
      } else {
        message.success(t('已提交 {0} 个模板文件后台导入，可关闭弹框后继续操作', [ingestResults.length]))
      }
      return ingestResults
    } catch (error) {
      console.error('Failed to import template excel:', error)
      message.error(error?.message || t('模板文件导入失败'))
    } finally {
      writeRef(creatingDatasource, false)
    }
  }

  function detectStructuredFileType(file = {}) {
    const name = String(file.name || '').toLowerCase()
    if (name.endsWith('.csv') || name.endsWith('.tsv')) return 'csv'
    if (name.endsWith('.json') || name.endsWith('.jsonl')) return 'json'
    if (name.endsWith('.parquet')) return 'parquet'
    if (name.endsWith('.sql')) return 'sql'
    return 'excel'
  }

  function openEditDatasourceModal(node = {}) {
    writeRef(datasourceModalMode, 'edit')
    writeRef(editingDatasource, node?.rawSource || node?.dataRef?.rawSource || node?.payload || node || null)
    writeRef(showDatasourceModal, true)
    void dataAccessStore?.fetchConnectors?.(projectIdValue())
  }

  async function handleUpdateDatasource(form = {}) {
    const currentEditingDatasource = readValue(editingDatasource) || {}
    const source = form?.sourceId || currentEditingDatasource.id || currentEditingDatasource.datasourceId
    if (!source) {
      message.error(t('未找到可编辑的数据来源'))
      return
    }
    writeRef(creatingDatasource, true)
    try {
      const payload = form.updatePayload || {
        name: form.name,
        type: form.type,
        description: form.description || '',
        tags: [...(form.tags || [])],
        domain_tags: [...(form.domain_tags || [])],
        config: {
          ...(currentEditingDatasource.config || {}),
        },
      }
      const updated = await dataAccessStore.updateDataSource(source, payload, projectIdValue())
      await loadWorkbenchResources()
      const updatedSourceId = updated?.id || source
      writeRef(activeRailTab, 'data')
      writeRef(selectedWorkbenchResource, null)
      writeRef(selectedTreeKey, updatedSourceId ? `source-${updatedSourceId}` : (currentTreeGroups().data?.[0]?.key || ''))
      writeRef(showDatasourceModal, false)
      writeRef(editingDatasource, null)
      writeRef(datasourceModalMode, 'create')
      message.success(t('数据来源已保存'))
    } catch (error) {
      console.error('Failed to update workbench datasource:', error)
      message.error(error?.message || t('数据来源保存失败'))
    } finally {
      writeRef(creatingDatasource, false)
    }
  }

  function handleDatasourceRowAction(action, node, event) {
    event?.stopPropagation?.()
    const data = resolveTreeSlotNode(node)
    if (!data) return
    writeRef(selectedWorkbenchResource, null)
    writeRef(selectedTreeKey, data.key)
    if (action === 'edit') {
      openEditDatasourceModal(data)
      return
    }
    if (action === 'delete') {
      confirmDeleteDatasource(data)
    }
  }

  async function confirmDeleteDatasource(node = {}) {
    const data = resolveTreeSlotNode(node) || node || {}
    const sourceId = data.datasourceId || data.id || data.rawSource?.id || data.payload?.id
    if (!sourceId) {
      message.warning(t('未找到可删除的数据来源'))
      return
    }
    const pid = projectIdValue()
    const sourceName = data.title || data.name || data.rawSource?.name || t('当前数据来源')
    // 影响面只是提示：拿不到（权限/网络）也要让用户能继续删，后端仍会执行依赖清理。
    const impact = dataAccessStore?.getDeletionImpact
      ? await dataAccessStore.getDeletionImpact(pid, [Number(sourceId)])
      : null
    const fileCount = Number(impact?.counts?.uploaded_files || 0)
    confirmDatasourceDelete({
      subject: t('数据来源「{0}」', [sourceName]),
      impacts: [
        ...buildDatasourceDeletionImpactLines(impact),
        ...DATASOURCE_DELETE_IMPACTS,
      ],
      purgeFilesOption: fileCount
        ? {
            count: fileCount,
            sizeText: formatImpactBytes(impact?.total_file_size),
            defaultChecked: true,
          }
        : null,
      async onOk({ purgeFiles }) {
        try {
          await dataAccessStore.deleteDataSource(sourceId, pid, { purgeFiles })
        } catch (e) {
          message.error(e?.response?.data?.message || e?.message || t('数据来源删除失败'))
          throw e
        }
        await loadWorkbenchResources()
        writeRef(selectedWorkbenchResource, null)
        const first = currentTreeGroups().data?.[0]
        if (first) {
          writeRef(selectedTreeKey, first.key)
          writeRef(selectedTreeNode, first)
          openRightContextPanel(first.defaultDrawerTab)
        } else {
          writeRef(selectedTreeKey, '')
          writeRef(selectedTreeNode, null)
        }
        message.success(
          purgeFiles === false
            ? t('数据来源已删除（上传原件已保留在资料库）')
            : t('数据来源已删除'),
        )
      },
    })
  }

  return {
    openAiWorkbenchForDatasourceTask,
    prefillAiWorkbenchForDatasourceTask,
    collectDataSources,
    findDatasourceNodeById,
    openCreateDatasourceModal,
    openFileDatasourceUploadModal,
    handleCreateDatasource,
    handleUploadFileDatasources,
    handleUploadTemplateExcel,
    handleCheckTemplateExcel,
    handleImportTemplateExcel,
    openEditDatasourceModal,
    handleUpdateDatasource,
    handleDatasourceRowAction,
    confirmDeleteDatasource,
    startUploadedFilesHarnessAnalysis,
  }
}

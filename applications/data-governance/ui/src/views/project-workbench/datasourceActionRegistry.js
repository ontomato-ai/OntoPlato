import { t } from '@/i18n'
const FILE_DATASOURCE_TYPES = new Set(['excel', 'csv', 'json', 'parquet', 'document_source'])
const RELATIONAL_DATASOURCE_TYPES = new Set(['mysql', 'polardb', 'postgresql', 'oracle', 'sqlserver', 'dm'])
const IDENTITY_SCAN_DATASOURCE_TYPES = new Set([
  ...[...FILE_DATASOURCE_TYPES].filter(type => type !== 'document_source'),
  'http_api',
  'api_source',
])
const DATASOURCE_MANAGE_DISABLED_REASON = t('当前账号没有管理数据来源的权限')

export const DATASOURCE_ACTION_GROUPS = Object.freeze({
  ai: Object.freeze({ key: 'ai', label: t('AI 治理') }),
  quality: Object.freeze({ key: 'quality', label: t('质量治理') }),
  source: Object.freeze({ key: 'source', label: t('数据来源') }),
  management: Object.freeze({ key: 'management', label: t('管理') }),
})

export const DATASOURCE_ACTION_ICONS = Object.freeze({
  scan_source_changes: 'scan-source-changes',
  scan_source_identity: 'scan-source-changes',
  scan_data_change: 'scan-data-change',
  configure_source_change_policy: 'source-change-policy',
  start_source_cdc: 'start-source-cdc',
  pause_source_cdc: 'pause-source-cdc',
  resume_source_cdc: 'resume-source-cdc',
  stop_source_cdc: 'stop-source-cdc',
  recognize_schema: 'recognize-schema',
  direct_mapping_quick_modeling: 'direct-mapping',
  semantic_recognition: 'semantic-recognition',
  extract_knowledge: 'extract-knowledge',
  assess_quality: 'assess-quality',
  download_source_file: 'download-source-file',
  test_connection: 'test-connection',
  edit_datasource: 'edit-datasource',
  delete_datasource: 'delete-datasource',
})

const BASE_ACTIONS = Object.freeze([
  Object.freeze({
    key: 'recognize_schema',
    label: t('识别结构'),
    tooltip: t('识别或刷新数据来源的表结构与字段'),
    group: 'ai',
    type: 'primary',
  }),
  Object.freeze({
    key: 'direct_mapping_quick_modeling',
    // 2026-10-13（A 案命名统一）：「手动建模」已归画布，这个入口做的是**按数据来源铺本体**这件事
    // （表→对象、列→属性、外键→关系，零 AI、确定性），名字跟它实际干的事对齐。
    label: t('按数据来源铺本体'),
    tooltip: t('按数据来源 Schema 一次铺好：表→对象、列→属性、外键→关系（零 AI、确定性），复核后一次写入；要手动改对象/关系请用「手动建模」画布'),
    group: 'ai',
  }),
  Object.freeze({
    key: 'semantic_recognition',
    label: t('语义识别'),
    tooltip: t('让 AI 对表结构和字段进行语义识别：补充中文语义描述、翻译表名'),
    group: 'ai',
  }),
  Object.freeze({
    key: 'extract_knowledge',
    label: t('知识提取'),
    tooltip: t('基于当前数据来源提取对象、关系、术语、规则和流程等知识资产'),
    group: 'ai',
  }),
  Object.freeze({
    key: 'assess_quality',
    label: t('质量评估'),
    tooltip: t('打开独立质量评估任务'),
    group: 'quality',
  }),
  Object.freeze({
    key: 'scan_source_changes',
    label: t('扫描结构变更'),
    tooltip: t('检查源表结构是否变化；不会处理“身份未扫描”状态'),
    group: 'source',
  }),
  Object.freeze({
    key: 'configure_source_change_policy',
    label: t('变更策略'),
    tooltip: t('配置当前数据来源的结构与数据变更监测策略'),
    group: 'source',
  }),
])

const MANAGEMENT_ACTIONS = Object.freeze([
  Object.freeze({
    key: 'edit_datasource',
    label: t('编辑数据来源'),
    tooltip: t('编辑当前数据来源'),
    group: 'management',
  }),
  Object.freeze({
    key: 'delete_datasource',
    label: t('删除数据来源'),
    tooltip: t('删除当前数据来源'),
    group: 'management',
    danger: true,
  }),
  // 用户 2026-09-25：批量删除移到「行尾更多菜单」里、删除数据来源的下方（原来挂在左树底部固定区）。
  // 点击效果与原来的批量删除一致：进入批量选择模式，勾选后统一确认删除。
  Object.freeze({
    key: 'batch_delete_datasource',
    label: t('批量删除数据来源'),
    tooltip: t('进入批量选择，勾选数据来源后统一删除'),
    group: 'management',
    danger: true,
  }),
])

function isFileDatasource(source = {}) {
  return FILE_DATASOURCE_TYPES.has(String(source.type || '').trim().toLowerCase())
}

function isRelationalDatasource(source = {}) {
  return RELATIONAL_DATASOURCE_TYPES.has(String(source.type || '').trim().toLowerCase())
}

function isPolicyObject(value) {
  return Boolean(value && typeof value === 'object' && !Array.isArray(value))
}

function unwrapSourceChangePolicy(value) {
  if (!isPolicyObject(value)) return {}
  for (const key of ['policy', 'sourceChange', 'source_change']) {
    if (isPolicyObject(value[key])) return value[key]
  }
  return value
}

function mergeSourceChangePolicy(base = {}, override = {}) {
  const merged = { ...base }
  for (const [key, value] of Object.entries(override)) {
    merged[key] = isPolicyObject(value) && isPolicyObject(merged[key])
      ? mergeSourceChangePolicy(merged[key], value)
      : value
  }
  return merged
}

function resolveSourceMonitoringPolicy(source = {}, context = {}) {
  const config = isPolicyObject(source.config) ? source.config : {}
  const projectPolicy = unwrapSourceChangePolicy(
    context.sourceChangePolicy
    || context.source_change_policy
    || context.projectSourceChangePolicy
    || context.project_source_change_policy,
  )
  const sourcePolicy = unwrapSourceChangePolicy(
    config.source_change_policy || config.sourceChangePolicy,
  )
  return {
    policy: mergeSourceChangePolicy(projectPolicy, sourcePolicy),
    hasProjectPolicy: Object.keys(projectPolicy).length > 0,
    hasSourcePolicy: Object.keys(sourcePolicy).length > 0,
  }
}

function monitoringPolicyLabel({ hasProjectPolicy, hasSourcePolicy }) {
  if (hasSourcePolicy) return t('当前数据来源变更策略')
  if (hasProjectPolicy) return t('项目变更策略')
  return t('变更策略')
}

function sourceMonitoringAction(source = {}, context = {}) {
  if (!isRelationalDatasource(source)) return null
  const { policy, hasProjectPolicy, hasSourcePolicy } = resolveSourceMonitoringPolicy(source, context)
  const dataPolicy = policy.data || {}
  const dataMode = String(dataPolicy.mode || '').trim().toLowerCase()
  const policyLabel = monitoringPolicyLabel({ hasProjectPolicy, hasSourcePolicy })
  const monitoringEnabled = policy.enabled !== false
  const dataModeConfigured = monitoringEnabled && ['cdc', 'hybrid'].includes(dataMode)
  const nativeModeActive = ['cdc', 'hybrid'].includes(dataMode)

  // 水位/稳定身份字段可能来自变更策略的 data 段，或「认证增量能力」后落进数据来源 config
  const sourceConfig = isPolicyObject(source.config) ? source.config : {}
  const capabilities = isPolicyObject(sourceConfig.cdc_capabilities) ? sourceConfig.cdc_capabilities : {}
  const nativeCertified = Boolean(capabilities.native_cdc && capabilities.transaction_position)
  const cursorCertified = Boolean(capabilities.cursor_incremental)
  const watermarkField = String(
    dataPolicy.watermark_field || sourceConfig.cdc_watermark_field || ''
  ).trim()
  const stableKeyFields = (
    Array.isArray(dataPolicy.stable_key_fields) && dataPolicy.stable_key_fields.length
      ? dataPolicy.stable_key_fields
      : Array.isArray(sourceConfig.cdc_stable_key_fields)
        ? sourceConfig.cdc_stable_key_fields
        : []
  ).filter(value => String(value || '').trim())
  // 原生 CDC 只需稳定身份字段（水位字段由变更日志天然提供）；游标轮询两者都需要。
  const identityConfigured = nativeModeActive
    ? Boolean(stableKeyFields.length)
    : Boolean(watermarkField && stableKeyFields.length)
  const capabilityCertified = nativeModeActive ? nativeCertified : cursorCertified

  const disabledReason = !monitoringEnabled
    ? t('{0}已停用变更监测', [policyLabel])
    : !dataModeConfigured
      ? t('{0}未将数据变更模式配置为 CDC 或轮询 + CDC', [policyLabel])
      : !identityConfigured
        ? (nativeModeActive
          ? t('请先在「变更策略 → 数据变更监测」中配置稳定身份字段，并完成原生 CDC 能力认证')
          : t('请先在「变更策略 → 数据变更监测」中配置水位字段和稳定身份字段，并完成增量能力认证'))
        : !capabilityCertified
          ? (nativeModeActive
            ? t('请先在「变更策略 → 数据变更监测」中执行原生 CDC 能力认证（需数据库开启 binlog/逻辑复制）')
            : t('请先在「变更策略 → 数据变更监测」中执行增量能力认证'))
          : ''

  const task = source.latest_cdc_task || source.latestCDCTask || source.sync_readiness?.cdc_task || {}
  const taskStatus = String(task.status || '').trim().toLowerCase()
  const taskMode = String(task.mode || '').trim().toLowerCase()
  const taskModeLabel = taskMode === 'native' ? t('原生 CDC') : taskMode === 'cursor' ? t('游标轮询') : ''
  const startDisabled = !dataModeConfigured || !identityConfigured || !capabilityCertified
  if (taskStatus === 'running') {
    return {
      key: 'stop_source_cdc',
      label: t('停止增量监测'),
      tooltip: t('停止当前数据来源的增量监测任务{0}；已记录的变更和检查点会保留', [taskModeLabel ? `（${taskModeLabel}）` : '']),
      group: 'source',
    }
  }
  if (taskStatus === 'paused') {
    return {
      key: 'resume_source_cdc',
      label: t('恢复增量监测'),
      tooltip: t('按{0}恢复最近一次增量监测任务{1}', [policyLabel, taskModeLabel ? `（${taskModeLabel}）` : '']),
      group: 'source',
      disabled: startDisabled,
      disabledReason: startDisabled ? disabledReason : '',
    }
  }
  return {
    key: 'start_source_cdc',
    label: t('启动增量监测'),
    tooltip: t('按{0}启动增量监测任务', [policyLabel]),
    group: 'source',
    disabled: startDisabled,
    disabledReason: startDisabled ? disabledReason : '',
  }
}

function scanDataChangeAction(source = {}, context = {}) {
  if (!isRelationalDatasource(source)) return null
  const { policy } = resolveSourceMonitoringPolicy(source, context)
  const dataPolicy = policy.data || {}
  const dataMode = String(dataPolicy.mode || '').trim().toLowerCase()
  const monitoringEnabled = policy.enabled !== false
  const dataModeConfigured = monitoringEnabled && ['polling', 'cdc', 'hybrid'].includes(dataMode)
  return {
    key: 'scan_data_change',
    label: t('扫描数据变更'),
    tooltip: t('立即拉取当前数据变更并生成待确认的数据变更批次'),
    group: 'source',
    disabled: !dataModeConfigured,
    disabledReason: dataModeConfigured
      ? ''
      : t('请先在「变更策略 → 数据变更监测」中配置数据变更模式（游标轮询 / CDC）'),
  }
}

function scanIdentityAction(source = {}) {
  const sourceType = String(source.type || source.datasourceType || '').trim().toLowerCase()
  if (!IDENTITY_SCAN_DATASOURCE_TYPES.has(sourceType)) return null
  return {
    key: 'scan_source_identity',
    label: t('扫描身份'),
    tooltip: t('全量扫描当前数据来源的表数据，确认记录的唯一身份；大表可能需要较长时间'),
    group: 'source',
  }
}

function resolveActionState(source = {}, context = {}, actionKey = '') {
  const sourceStates = source.actionStates || source.action_states || {}
  const contextStates = context.actionStates || context.action_states || {}
  return {
    ...(sourceStates[actionKey] || {}),
    ...(contextStates[actionKey] || {}),
  }
}

function projectAction(action, source, context, groupStart = false) {
  const state = resolveActionState(source, context, action.key)
  const permissionDenied = context.canManage === false && action.key !== 'download_source_file'
  const actionDisabledReason = String(action.disabledReason || action.disabled_reason || '').trim()
  const disabledReason = permissionDenied
    ? DATASOURCE_MANAGE_DISABLED_REASON
    : String(state.disabledReason || state.disabled_reason || actionDisabledReason).trim()
  return {
    ...action,
    iconKey: DATASOURCE_ACTION_ICONS[action.key],
    sourceId: source.id,
    groupStart,
    disabled: Boolean(permissionDenied || action.disabled || state.disabled || disabledReason),
    disabledReason,
    danger: Boolean(action.danger),
  }
}

export function buildDatasourceResourceActions(source = {}, context = {}) {
  const apiSource = ['http_api', 'api_source'].includes(String(source.type || source.datasourceType || '').toLowerCase())
  const sourceType = String(source.type || source.datasourceType || '').toLowerCase()
  const sourceAction = isFileDatasource(source)
    ? {
        key: 'download_source_file',
        label: t('下载源文件'),
        tooltip: t('下载源文件'),
        group: 'source',
      }
    : {
        key: 'test_connection',
        label: t('测试连接'),
        tooltip: t('测试当前数据来源连接'),
        group: 'source',
      }
  const monitoringAction = sourceMonitoringAction(source, context)
  const dataChangeScanAction = scanDataChangeAction(source, context)
  const identityScanAction = scanIdentityAction(source)
  // 「识别结构」对不同数据来源含义不同：文件源是重新解析并可在向导里纠正表头，
  // 关系型数据库是确定性读取 DDL + 采样（并非 AI）。这里按类型给出明确 tooltip。
  const recognizeSchemaTooltip = isFileDatasource(source)
    ? t('重新解析文件，识别表头与字段结构；可在向导中纠正表头行与数据起始行')
    : RELATIONAL_DATASOURCE_TYPES.has(sourceType)
      ? t('从数据库 DDL 与受控采样确定性读取表结构（不使用 AI）')
      : t('识别或刷新数据来源的表结构与字段')
  const definitions = [
    ...BASE_ACTIONS
      .filter(action => !(apiSource && (action.key === 'recognize_schema' || action.key === 'direct_mapping_quick_modeling')))
      .map(action => (
        action.key === 'recognize_schema' ? { ...action, tooltip: recognizeSchemaTooltip } : action
      )),
    ...(identityScanAction ? [identityScanAction] : []),
    sourceAction,
    ...(dataChangeScanAction ? [dataChangeScanAction] : []),
    ...(monitoringAction ? [monitoringAction] : []),
    ...MANAGEMENT_ACTIONS,
  ]

  return definitions.map((action, index) => (
    projectAction(action, source, context, index > 0 && definitions[index - 1].group !== action.group)
  ))
}

export function datasourceActionTooltip(action = {}) {
  return action.disabledReason || action.tooltip || action.label || t('执行操作')
}

// 右侧浮框底部操作按钮栏的 2-4 字短标签：图标下方直接展示功能名，用户无需悬停
const ACTION_SHORT_LABELS = Object.freeze({
  recognize_schema: t('识别结构'),
  direct_mapping_quick_modeling: t('铺本体'),
  semantic_recognition: t('语义识别'),
  extract_knowledge: t('知识提取'),
  assess_quality: t('质量评估'),
  scan_source_changes: t('扫描变更'),
  scan_data_change: t('扫描数据'),
  configure_source_change_policy: t('变更策略'),
  start_source_cdc: t('启动监测'),
  pause_source_cdc: t('暂停监测'),
  resume_source_cdc: t('恢复监测'),
  stop_source_cdc: t('停止监测'),
  edit_datasource: t('编辑'),
  delete_datasource: t('删除'),
  batch_delete_datasource: t('批量删除'),
  download_source_file: t('下载文件'),
  test_connection: t('测试连接'),
  open_mapping: t('打开映射'),
  create_release_candidate: t('发布候选'),
  focus_changed_graph: t('变更图谱'),
  open_change_graph: t('变更图谱'),
  merge_changes_with_ai: t('AI融合'),
  create_knowledge_asset: t('新增素材'),
  edit_knowledge_asset: t('编辑素材'),
  delete_knowledge_asset: t('删除素材'),
  model_with_knowledge_asset: t('AI建模'),
  resolve_knowledge_conflict: t('处理冲突'),
  validate_business_question: t('验证问题'),
  generate_question_analytics_semantics: t('生成语义'),
  ask_ai_handle_question_next_step: t('AI建议'),
  create_datasource: t('新增数据来源'),
  sediment_flow_all: t('沉淀素材'),
})

export function resolveActionShortLabel(action = {}) {
  const key = String(action?.key || '')
  const mapped = ACTION_SHORT_LABELS[key]
  if (mapped) return mapped
  const label = String(action?.label || action?.tooltip || '').replace(/\s+/g, '').trim()
  if (!label) return t('操作')
  // 中英混排标签直接截断前 4 个字符即可读（例如"识别Schema"→"识别Sche"过长时视觉上仍可接受）
  return label.slice(0, 4)
}


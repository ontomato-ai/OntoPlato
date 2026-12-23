/**
 * 变更监测能力文案（纯函数）。
 *
 * 事实源是后端 `GET /api/v1/data-access/connectors` 返回的
 * `connector.change_monitoring` 块（见 backend/services/connector_manager.py
 * 的 `build_change_monitoring_capability`），前端不再按数据来源类型硬编码
 * 「谁支持原生 CDC / 谁能删测」——历史上就是这个硬编码让 Oracle / 达梦 / SQL Server
 * 在变更策略里能选 CDC，而认证必然失败（2026-09-24 登记）。
 */
import { t } from '@/i18n'


export const DATA_MODE_LABELS = Object.freeze({
  cursor: t('游标轮询'),
  native_cdc: t('原生 CDC'),
  scheduled_incremental: t('定时增量同步'),
  reparse: t('重新解析 / 重新导入对账'),
})

const KNOWN_DATA_MODES = Object.keys(DATA_MODE_LABELS)

export function normalizeChangeMonitoring(block) {
  const raw = block && typeof block === 'object' ? block : {}
  const dataModes = Array.isArray(raw.data_modes)
    ? raw.data_modes.map((item) => String(item || '').trim().toLowerCase()).filter(Boolean)
    : []
  return {
    connectorType: String(raw.connector_type || '').trim().toLowerCase(),
    schemaDrift: raw.schema_drift === true,
    dataModes: dataModes.filter((mode) => KNOWN_DATA_MODES.includes(mode)),
    nativeCdcMechanism: raw.native_cdc_mechanism ? String(raw.native_cdc_mechanism) : null,
    deleteEvents: raw.delete_events === true,
    nativeCdcConnectors: Array.isArray(raw.native_cdc_connectors) ? [...raw.native_cdc_connectors] : [],
  }
}

export function supportsDataMode(block, mode) {
  return normalizeChangeMonitoring(block).dataModes.includes(String(mode || '').toLowerCase())
}

export function nativeCdcMechanismLabel(mechanism) {
  if (mechanism === 'binlog') return t('订阅 MySQL binlog')
  if (mechanism === 'logical_replication') return t('订阅 PostgreSQL 逻辑复制')
  return t('订阅数据库变更日志')
}

export function nativeCdcConnectorsLabel(block) {
  const connectors = normalizeChangeMonitoring(block).nativeCdcConnectors
  const labels = { mysql: 'MySQL', polardb: 'PolarDB', postgresql: 'PostgreSQL' }
  if (!connectors.length) return 'MySQL / PolarDB / PostgreSQL'
  return connectors.map((item) => labels[String(item).toLowerCase()] || String(item).toUpperCase()).join(' / ')
}

export function dataChangeModeLabel(block) {
  const normalized = normalizeChangeMonitoring(block)
  const parts = []
  if (normalized.dataModes.includes('cursor')) {
    parts.push(normalized.dataModes.includes('native_cdc')
      ? t('游标轮询 + 原生 CDC（{0}）', [nativeCdcMechanismLabel(normalized.nativeCdcMechanism)])
      : t('游标轮询（按水位字段轮询，需能力认证）'))
  } else if (normalized.dataModes.includes('native_cdc')) {
    parts.push(t('原生 CDC（{0}）', [nativeCdcMechanismLabel(normalized.nativeCdcMechanism)]))
  }
  if (normalized.dataModes.includes('scheduled_incremental')) parts.push(t('定时增量同步（Cron 窗口 + Checkpoint）'))
  if (normalized.dataModes.includes('reparse')) parts.push(t('重新解析 / 重新导入对账'))
  return parts.join('；') || t('暂不支持')
}

/**
 * 「本数据来源支持哪些变更监测」摘要行：接入弹框与变更策略共用同一份文案。
 * 返回 [{ key, label, value, tone }]，tone ∈ ok | muted | warn。
 */
export function changeMonitoringSummaryRows(block, options = {}) {
  const normalized = normalizeChangeMonitoring(block)
  const category = String(options.category || '').toLowerCase()
  const rows = [
    {
      key: 'schema_drift',
      label: t('结构变更监测'),
      value: normalized.schemaDrift ? '支持（定时扫描 / 手工扫描，变更进入变更待办）' : '不支持',
      tone: normalized.schemaDrift ? 'ok' : 'muted',
    },
    {
      key: 'data_change',
      label: t('数据变更监测'),
      value: dataChangeModeLabel(block),
      tone: normalized.dataModes.length ? 'ok' : 'muted',
    },
  ]
  if (normalized.dataModes.length) {
    rows.push({
      key: 'delete_events',
      label: t('删除 / 墓碑检测'),
      value: normalized.deleteEvents
        ? '支持（随原生 CDC 事件捕获）'
        : '不支持（删除只能靠全量同步对账发现）',
      tone: normalized.deleteEvents ? 'ok' : 'warn',
    })
  }
  return rows
}

/** 变更策略「数据变更模式」下拉选项：按能力收敛，做不到的模式不出现。 */
export function dataModeOptionsFor(block) {
  const normalized = normalizeChangeMonitoring(block)
  const options = [{ label: t('不监测数据'), value: 'disabled' }]
  if (normalized.dataModes.includes('cursor')) options.push({ label: t('游标轮询'), value: 'polling' })
  if (normalized.dataModes.includes('native_cdc')) {
    options.push({ label: t('CDC（需认证）'), value: 'cdc' })
    options.push({ label: t('轮询 + CDC（需认证）'), value: 'hybrid' })
  }
  return options
}

/**
 * 已保存但当前类型做不到的模式：仍然显示（否则下拉会变空），但标注原因并禁用。
 * 返回 null 表示该模式可用。
 */
export function unsupportedDataModeOption(mode, block) {
  const normalized = normalizeChangeMonitoring(block)
  const value = String(mode || '').trim().toLowerCase()
  if (!value || value === 'disabled') return null
  if (value === 'polling') {
    if (normalized.dataModes.includes('cursor')) return null
    return { label: t('游标轮询（当前数据来源类型不支持增量轮询）'), value: 'polling', disabled: true }
  }
  if (value === 'cdc' || value === 'hybrid') {
    if (normalized.dataModes.includes('native_cdc')) return null
    const base = value === 'cdc' ? 'CDC' : t('轮询 + CDC')
    return {
      label: t('{0}（当前数据库类型不支持原生 CDC，仅 {1} 支持）', [base, nativeCdcConnectorsLabel(block)]),
      value,
      disabled: true,
    }
  }
  return null
}

/** 非「游标/CDC」类型在数据变更监测 TAB 的说明（数据库与文件/文档分开表述）。 */
export function nonRelationalMonitoringNotice(block, options = {}) {
  const normalized = normalizeChangeMonitoring(block)
  const category = String(options.category || '').toLowerCase()
  if (category === 'database' && !normalized.dataModes.length) {
    return {
      message: t('该数据库类型暂不支持变更监测'),
      description:
        t('目前只有关系型数据库（MySQL / PolarDB / PostgreSQL / Oracle / SQL Server / 达梦）参与结构变更与数据变更监测，以及文件型、API 类型数据来源；该类型仅支持结构与采样预览，变更需在源系统侧自行管理。'),
    }
  }
  return {
    message: t('该数据来源类型不使用游标/CDC 数据变更监测'),
    description:
      t('当前类型（文件、文档等）的数据变化通过重新解析、托管数据编辑与重新导入对账产生，不按水位字段轮询；本页数据监测字段不适用。'),
  }
}

/** 结构变更（DDL）探测方式说明：按能力而非类型判断原生 CDC 是否顺带抓 DDL。 */
export function schemaDriftDetectionHint(block, options = {}) {
  const normalized = normalizeChangeMonitoring(block)
  const type = normalized.connectorType
  if (!options.datasourceId) return ''
  if (!normalized.schemaDrift) return t('当前数据来源类型不参与结构变更扫描，结构变化需在源系统侧自行管理。')
  if (normalized.dataModes.includes('native_cdc')) {
    if (type === 'mysql' || type === 'polardb') {
      return t('该数据来源在「数据变更监测」以原生 CDC 运行时，DDL 会通过 binlog 的 QueryEvent 被实时捕获并触发结构重扫；未运行原生 CDC 时，结构变化依赖定时计划或手工扫描。')
    }
    if (type === 'postgresql') {
      return t('PostgreSQL 的逻辑复制（pgoutput）不携带 DDL，即使启用了原生 CDC，结构变化仍需依赖定时计划或手工扫描。')
    }
  }
  if (normalized.dataModes.includes('reparse')) {
    return t('当前数据来源类型通过重新解析 / 重新导入对比发现结构变化，结构变化依赖定时计划或手工扫描。')
  }
  if (normalized.dataModes.includes('scheduled_incremental')) {
    return t('API 数据来源的结构变化按定时计划重新发现资源结构，也可手工扫描。')
  }
  return t('当前数据来源类型通过游标轮询发现数据变化，结构变化依赖定时计划或手工扫描。')
}

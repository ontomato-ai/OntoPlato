import { parseAppTimestamp } from './time.js'

// API 源策略/派发来自 utc_now 的 UTC 无时区列；先补时区，再交给现有时间工具。
// 不改变 time.js 对旧接口「无时区北京时间」的兼容口径。
export function apiSourceTime(value) {
  if (value == null || value === '') return null
  if (typeof value !== 'string') return value
  const raw = value.trim()
  return /^\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}(?::\d{2}(?:\.\d{1,6})?)?$/.test(raw)
    ? `${raw.replace(' ', 'T')}Z`
    : raw
}

export function apiDispatchTime(dispatch) {
  return apiSourceTime(dispatch?.scheduled_for || dispatch?.created_at)
}

function timestamp(value) {
  return parseAppTimestamp(apiSourceTime(value), Number.NEGATIVE_INFINITY)
}

export function sortApiSourceDispatches(dispatches = []) {
  return [...dispatches].sort((a, b) => (
    (timestamp(apiDispatchTime(b)) - timestamp(apiDispatchTime(a)))
    || Number(b.id || 0) - Number(a.id || 0)
  ))
}

// 已派发策略始终在前；从未派发按创建时间倒序，同一时间以编号倒序稳定排列。
export function sortApiSourcePolicies(policies = []) {
  return [...policies].sort((a, b) => {
    const dispatched = Number(Boolean(b.latest_dispatch)) - Number(Boolean(a.latest_dispatch))
    if (dispatched) return dispatched
    const aTime = a.latest_dispatch ? apiDispatchTime(a.latest_dispatch) : a.created_at
    const bTime = b.latest_dispatch ? apiDispatchTime(b.latest_dispatch) : b.created_at
    return (timestamp(bTime) - timestamp(aTime)) || Number(b.id || 0) - Number(a.id || 0)
  })
}

// API 失败字段历史上可能是 Python dict repr；尽量提取业务摘要，同时保留原文供技术排查。
export function apiSourceError(error) {
  const raw = error == null ? '' : String(error).trim()
  if (!raw) return { message: '', code: '', details: '' }
  let payload = null
  try {
    const parsed = JSON.parse(raw)
    if (parsed && typeof parsed === 'object' && !Array.isArray(parsed)) payload = parsed
  } catch { /* Python repr and plain text are handled below. */ }
  if (!payload && /^[{[]/.test(raw)) {
    const field = key => {
      const match = raw.match(new RegExp(`[\\"']${key}[\\"']\\s*:\\s*([\\"'])(.*?)\\1`, 's'))
      return match?.[2] || ''
    }
    payload = { message: field('message') || field('detail'), code: field('code') || field('error_code') }
  }
  if (!payload) return { message: raw, code: '', details: '' }
  const unwrap = value => {
    if (typeof value === 'string') return value.trim()
    if (value && typeof value === 'object') return String(value.message || value.detail || value.error || '').trim()
    return ''
  }
  const message = unwrap(payload.message || payload.detail || payload.error)
  const code = String(payload.code || payload.error_code || '').trim()
  const details = raw
  return { message: message || (code ? `请求失败（${code}）` : raw), code, details }
}

export function apiSourceRetryable(dispatch) {
  return String(dispatch?.status || '').toLowerCase() === 'pending' && Boolean(String(dispatch?.error_message || '').trim())
}

export function apiSourceFailedReleaseCandidateId(dispatch) {
  const value = dispatch?.release_candidate_id ?? dispatch?.release_payload?.scope_config?.release_candidate_id
  return value == null || value === '' ? null : String(value)
}

export function apiBindingPresentation(binding = {}) {
  const source = binding.datasource_name || (binding.datasource_id != null ? `数据来源 #${binding.datasource_id}` : binding.provider_key || binding.connector_key || '未知数据来源')
  const table = binding.table_label || binding.resource_name || binding.remote_resource_id || `绑定 #${binding.id}`
  const technical = [
    binding.remote_resource_id != null && `资源 ID：${binding.remote_resource_id}`,
    binding.resource_name && `资源名：${binding.resource_name}`,
    binding.id != null && `绑定 ID：${binding.id}`,
    binding.datasource_id != null && `数据来源 ID：${binding.datasource_id}`,
  ].filter(Boolean).join(' · ')
  return { source: String(source), table: String(table), label: `${source} · ${table}`, technical }
}

export function policySourceBindings(policy = {}, bindings = []) {
  const ids = Array.isArray(policy.resource_binding_ids) && policy.resource_binding_ids.length
    ? policy.resource_binding_ids
    : policy.resource_binding_id != null ? [policy.resource_binding_id] : []
  const byId = new Map(bindings.map(binding => [String(binding.id), binding]))
  return [...new Set(ids.map(String))].map(id => {
    const binding = byId.get(id)
    return binding
      ? { id, ...apiBindingPresentation(binding) }
      : { id, source: '', table: '', label: `绑定 #${id}（来源信息不可用）`, technical: `绑定 ID：${id}` }
  })
}

// 历史来源只读记录内的冻结事实，不能用当前 bindings 补写过去的名称。
export function frozenSourceRows(record) {
  const text = value => value == null ? '' : String(value).trim()
  const list = value => Array.isArray(value) ? value : []
  const normalize = (source, context = {}) => {
    if (!source || typeof source !== 'object' || Array.isArray(source)) return null
    const datasourceId = text(source.datasource_id ?? context.datasource_id)
    const bindingId = text(source.resource_binding_id ?? source.binding_id)
    const resourceId = text(source.resource_id ?? source.remote_resource_id)
    const tableName = text(source.table_name)
    const tableLabel = text(source.table_label)
    const scanId = text(source.scan_id)
    if (![datasourceId, bindingId, resourceId, tableName, tableLabel, scanId].some(Boolean)) return null
    return {
      labelOrigin: text(source.display_label_origin),
      datasourceName: text(source.datasource_name ?? context.datasource_name) || (datasourceId ? `数据来源 #${datasourceId}` : '未知数据来源'),
      tableLabel,
      tableName: tableName || (resourceId ? `资源 ${resourceId}` : bindingId ? `绑定 #${bindingId}` : scanId ? `扫描 ${scanId}` : ''),
      bindingId,
      resourceId,
      datasourceId,
      key: JSON.stringify([datasourceId || text(source.datasource_name ?? context.datasource_name), bindingId, resourceId, tableName || tableLabel, scanId]),
    }
  }
  const unique = rows => [...new Map(rows.filter(Boolean).map(row => [row.key, row])).values()]
  const tables = unique(list(record?.source_tables).map(source => normalize(source)))
  if (tables.length) return tables

  const fromContract = contract => {
    if (!contract || typeof contract !== 'object') return []
    const rows = list(contract.resources).map(source => normalize(source, contract)).filter(Boolean)
    const singleResource = text(contract.resource_id ?? contract.remote_resource_id)
    const singleBinding = text(contract.resource_binding_id ?? contract.binding_id)
    if ((singleResource || singleBinding) && !rows.some(row => (
      (!singleResource || row.resourceId === singleResource) && (!singleBinding || row.bindingId === singleBinding)
    ))) {
      rows.push(normalize({ resource_id: singleResource, binding_id: singleBinding }, contract))
    }
    const resourceIds = [...new Set([
      ...list(contract.resource_ids), contract.resource_id,
    ].map(text).filter(Boolean))]
    const bindingIds = [...new Set([
      ...list(contract.resource_binding_ids), ...list(contract.binding_ids),
      contract.resource_binding_id, contract.binding_id,
    ].map(text).filter(Boolean))]
    // resources 中的配对是事实；额外 ID 只保留其已知身份，不猜测对应关系。
    for (const resourceId of resourceIds) {
      if (!rows.some(row => row.resourceId === resourceId)) {
        rows.push(normalize({ resource_id: resourceId }, contract))
      }
    }
    for (const bindingId of bindingIds) {
      if (!rows.some(row => row.bindingId === bindingId)) {
        rows.push(normalize({ binding_id: bindingId }, contract))
      }
    }
    return unique(rows)
  }
  const scoped = fromContract(record?.scope_config?.api_source_sync)
  return scoped.length ? scoped : fromContract(record)
}

export function matchesApiSourcePolicy(policy, bindings, query) {
  const keyword = String(query || '').trim().toLowerCase()
  if (!keyword) return true
  return [policy.name, policy.id, policy.latest_dispatch?.release_batch_id,
    ...policySourceBindings(policy, bindings).flatMap(source => [source.label, source.technical]),
  ].filter(value => value != null).join(' ').toLowerCase().includes(keyword)
}

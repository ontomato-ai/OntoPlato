import { parseAppTimestamp } from '@/utils/time'
import { knowledgeAssetStatus } from './knowledgeAssetStatus.js'

export function resolveFlowLaneNames(nodes = [], participants = []) {
  const names = [...participants, ...nodes.map(node => node?.actor || node?.owner)]
  return [...new Set(names.map(name => String(name || '').trim()).filter(Boolean))]
}

export function buildFlowListRows(flows) {
  return flows.map(flow => {
    const nodes = Array.isArray(flow.nodes) ? flow.nodes : []
    const participants = Array.isArray(flow.participants) ? flow.participants : []
    const lanes = resolveFlowLaneNames(nodes, participants)
    const name = flow.name || flow.flow_name || flow.title || ''
    const updatedAt = flow.updated_at || flow.updatedAt || flow.created_at || flow.createdAt
    return {
      flow,
      name,
      updatedAt,
      timestamp: parseAppTimestamp(updatedAt, -Infinity),
      status: knowledgeAssetStatus(flow),
      nodeCount: nodes.length,
      laneCount: lanes.length,
      searchFields: [name, ...lanes].map(value => value.toLowerCase()),
    }
  }).sort((a, b) => b.timestamp - a.timestamp || Number(b.flow.id) - Number(a.flow.id))
}

export function filterFlowListRows(rows, query, status) {
  const keyword = query.trim().toLowerCase()
  return rows.filter(row => (!status || row.status.effectiveStatus === status)
    && (!keyword || row.searchFields.some(value => value.includes(keyword))))
}

export function paginateFlowList(rows, requestedPage, pageSize) {
  const page = Math.min(requestedPage, Math.max(1, Math.ceil(rows.length / pageSize)))
  return { page, rows: rows.slice((page - 1) * pageSize, page * pageSize) }
}

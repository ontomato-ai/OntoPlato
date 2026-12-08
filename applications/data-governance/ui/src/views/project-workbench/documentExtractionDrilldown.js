/**
 * 文档抽取下钻的纯函数层：文档 → 分片 → 知识 → 本体。
 *
 * 只做展示口径的组装与裁剪，不发请求、不改状态。放在这里是为了让「覆盖率怎么算、
 * 徽标怎么定色、未产出分片怎么标」有可单测的唯一定义，而不是散在组件模板里。
 */
import { t } from '@/i18n'


const KNOWLEDGE_TYPE_ORDER = ['object', 'relation', 'term', 'rule', 'flow', 'question']

export const KNOWLEDGE_TYPE_LABELS = {
  object: t('对象'),
  relation: t('关系'),
  term: t('术语'),
  rule: t('规则'),
  flow: t('流程'),
  question: t('业务问题'),
}

export const ONTOLOGY_TARGET_LABELS = {
  object: t('本体对象'),
  attribute: t('本体属性'),
  relation: t('本体关系'),
}

/** 分片定位来源的中文说法：权威写入不标注，派生定位必须标出来。 */
export const LINK_SOURCE_LABELS = {
  parsed_locator: t('按已存定位解析'),
  snippet_match: t('按原文逐字定位'),
}

function toNumber(value, fallback = 0) {
  const parsed = Number(value)
  return Number.isFinite(parsed) ? parsed : fallback
}

export function knowledgeTypeLabel(type) {
  return KNOWLEDGE_TYPE_LABELS[String(type || '').trim()] || String(type || '').trim()
}

export function ontologyTargetLabel(type) {
  return ONTOLOGY_TARGET_LABELS[String(type || '').trim()] || String(type || '').trim()
}

/** 覆盖徽标：把「分片被引用比例」压成一个可扫读的状态，而不是堆数字。 */
export function documentCoverageBadge(coverage) {
  const total = toNumber(coverage?.chunk_total)
  const cited = toNumber(coverage?.cited_chunk_total)
  if (!total) {
    return { tone: 'empty', label: t('无分片'), detail: t('这份资料还没有解析出分片') }
  }
  const ratio = cited / total
  const tone = ratio >= 0.9 ? 'good' : ratio >= 0.5 ? 'partial' : 'low'
  return {
    tone,
    label: t('{0}/{1} 分片有产出', [cited, total]),
    detail: t('覆盖率 {0}%', [Math.round(ratio * 100)]),
  }
}

/** 分片行：把后端的 knowledge/ontology_targets 归一成模板直接可渲染的形状。 */
export function formatChunkAnchor(chunk) {
  const parts = []
  const startLine = Number(chunk?.start_line)
  const endLine = Number(chunk?.end_line)
  if (Number.isFinite(startLine) && startLine > 0) {
    parts.push(
      Number.isFinite(endLine) && endLine > startLine
        ? t('第 {0}–{1} 行', [startLine, endLine])
        : t('第 {0} 行', [startLine]),
    )
  }
  const pageStart = Number(chunk?.page_start)
  const pageEnd = Number(chunk?.page_end)
  if (Number.isFinite(pageStart) && pageStart > 0) {
    parts.push(
      Number.isFinite(pageEnd) && pageEnd > pageStart
        ? t('第 {0}–{1} 页', [pageStart, pageEnd])
        : t('第 {0} 页', [pageStart]),
    )
  }
  return parts.join(' · ')
}

export function buildChunkRow(chunk) {
  const knowledge = Array.isArray(chunk?.knowledge) ? chunk.knowledge : []
  const targets = Array.isArray(chunk?.ontology_targets) ? chunk.ontology_targets : []
  const sortedKnowledge = [...knowledge].sort((left, right) => {
    const leftIndex = KNOWLEDGE_TYPE_ORDER.indexOf(String(left?.knowledge_type || ''))
    const rightIndex = KNOWLEDGE_TYPE_ORDER.indexOf(String(right?.knowledge_type || ''))
    const normalizedLeft = leftIndex === -1 ? KNOWLEDGE_TYPE_ORDER.length : leftIndex
    const normalizedRight = rightIndex === -1 ? KNOWLEDGE_TYPE_ORDER.length : rightIndex
    if (normalizedLeft !== normalizedRight) return normalizedLeft - normalizedRight
    return String(left?.name || '').localeCompare(String(right?.name || ''), 'zh-Hans-CN')
  })
  return {
    chunkIndex: toNumber(chunk?.chunk_index),
    chunkKey: String(chunk?.chunk_key || ''),
    chapterTitle: String(chunk?.chapter_title || ''),
    chapterNo: chunk?.chapter_no ?? null,
    charCount: toNumber(chunk?.char_count),
    tokenCount: chunk?.token_count ?? null,
    startLine: chunk?.start_line ?? null,
    endLine: chunk?.end_line ?? null,
    pageStart: chunk?.page_start ?? null,
    pageEnd: chunk?.page_end ?? null,
    // 锚点标签："第 3–5 行 · 第 2 页"；老分片没有锚点时不显示（不编造定位）
    anchorLabel: formatChunkAnchor(chunk),
    summary: String(chunk?.summary || ''),
    // 原文正文：优先用后端返回的完整分片正文（弹框里要能直接读），老接口只给 preview 时退回它
    content: String(chunk?.content ?? chunk?.content_preview ?? ''),
    contentTruncated: Boolean(chunk?.content_truncated),
    contentPreview: String(chunk?.content_preview || ''),
    cited: Boolean(chunk?.cited),
    knowledge: sortedKnowledge.map((item) => ({
      key: `${item?.knowledge_type || 'unknown'}#${item?.knowledge_id ?? ''}`,
      type: String(item?.knowledge_type || ''),
      typeLabel: knowledgeTypeLabel(item?.knowledge_type),
      knowledgeId: item?.knowledge_id ?? null,
      name: String(item?.name || ''),
      description: String(item?.description || ''),
      snippet: String(item?.snippet || ''),
      confidence: toNumber(item?.confidence),
      linkSource: String(item?.link_source || ''),
      // 分片定位有三种来源，展示时要让用户看得出差别（都不是"没有定位"）
      linkSourceLabel: LINK_SOURCE_LABELS[String(item?.link_source || '')] || '',
      endpoints: Array.isArray(item?.endpoints) ? item.endpoints.filter(Boolean) : [],
      ontologyTargets: (Array.isArray(item?.ontology_targets) ? item.ontology_targets : []).map((target) => ({
        type: String(target?.target_type || ''),
        typeLabel: ontologyTargetLabel(target?.target_type),
        key: String(target?.target_key || ''),
        role: String(target?.reference_role || ''),
        ontologyId: target?.ontology_id ?? null,
      })),
    })),
    ontologyTargets: targets.map((target) => ({
      type: String(target?.target_type || ''),
      typeLabel: ontologyTargetLabel(target?.target_type),
      key: String(target?.target_key || ''),
      ontologyId: target?.ontology_id ?? null,
    })),
  }
}

/** 下钻面板的完整视图模型：覆盖数字 + 分片行 + 未产出分片 + 定位不到分片的知识。 */
export function buildDocumentDrilldown(payload) {
  const coverage = payload?.coverage || {}
  const chunks = (Array.isArray(payload?.chunks) ? payload.chunks : []).map(buildChunkRow)
  return {
    found: Boolean(payload?.found),
    sourceId: payload?.source_id ?? null,
    sourceName: String(payload?.source_name || ''),
    sourceKind: String(payload?.source_kind || ''),
    chunkTotal: toNumber(payload?.chunk_total),
    truncated: Boolean(payload?.truncated),
    nextOffset: payload?.next_offset ?? null,
    coverage: {
      chunkTotal: toNumber(coverage.chunk_total),
      citedChunkTotal: toNumber(coverage.cited_chunk_total),
      uncitedChunkTotal: toNumber(coverage.uncited_chunk_total),
      citedChunkRatio: toNumber(coverage.cited_chunk_ratio),
      knowledgeTotal: toNumber(coverage.knowledge_total),
      knowledgeLinkedTotal: toNumber(coverage.knowledge_linked_total),
      knowledgeWithoutChunkLink: toNumber(coverage.knowledge_without_chunk_link),
      evidenceTotal: toNumber(coverage.evidence_total),
      evidenceWithoutChunkLink: toNumber(coverage.evidence_without_chunk_link),
      evidenceFromStoredLocator: toNumber(coverage.evidence_from_parsed_locator),
      ontologyLinkedKnowledgeTotal: toNumber(coverage.ontology_linked_knowledge_total),
    },
    badge: documentCoverageBadge(coverage),
    chunks,
    uncitedChunks: (Array.isArray(payload?.uncited_chunks) ? payload.uncited_chunks : []).map((item) => ({
      chunkIndex: toNumber(item?.chunk_index),
      chapterTitle: String(item?.chapter_title || ''),
      charCount: toNumber(item?.char_count),
      summary: String(item?.summary || ''),
    })),
    unplacedKnowledge: (Array.isArray(payload?.unplaced_knowledge) ? payload.unplaced_knowledge : []).map((item) => ({
      key: `${item?.knowledge_type || 'unknown'}#${item?.knowledge_id ?? ''}`,
      typeLabel: knowledgeTypeLabel(item?.knowledge_type),
      name: String(item?.name || ''),
      snippet: String(item?.snippet || ''),
    })),
  }
}

/** 过滤分片：全部 / 已产出 / 未产出（未产出 = 遗漏的怀疑对象）。 */
export function filterChunkRows(rows, filter) {
  const list = Array.isArray(rows) ? rows : []
  if (filter === 'cited') return list.filter((row) => row.cited)
  if (filter === 'uncited') return list.filter((row) => !row.cited)
  return list
}

/**
 * 选中分片：按当前筛选后的清单给"上一个 / 下一个"的分片序号。
 *
 * 弹框里要能连着读原文，所以翻页只在**当前可见清单**里走；到头了返回原值，
 * 让按钮能老实置灰，而不是绕回第一个（绕回去会让人以为漏读或重复读）。
 */
export function stepChunkIndex(rows, currentChunkIndex, step) {
  const list = Array.isArray(rows) ? rows : []
  if (!list.length) return null
  const currentPosition = list.findIndex((row) => row.chunkIndex === currentChunkIndex)
  if (currentPosition === -1) return list[0].chunkIndex
  const nextPosition = currentPosition + (step > 0 ? 1 : -1)
  if (nextPosition < 0 || nextPosition >= list.length) return currentChunkIndex
  return list[nextPosition].chunkIndex
}

/** 分片在清单里的位置（1 起），用于"第 3 / 12 个分片"这类提示；不在清单里返回 0。 */
export function chunkPositionLabel(rows, currentChunkIndex) {
  const list = Array.isArray(rows) ? rows : []
  const position = list.findIndex((row) => row.chunkIndex === currentChunkIndex)
  return position === -1 ? { position: 0, total: list.length } : { position: position + 1, total: list.length }
}

/** 面板顶部的一句话事实 + 需要注意的口径差异（数字来自平台，不来自模型自述）。 */
export function documentCoverageSummary(view) {
  if (!view || !view.found) return []
  const parts = []
  parts.push(t('{0} 个分片，{1} 个产出了知识', [view.chunkTotal, view.coverage.citedChunkTotal]))
  parts.push(t('{0} 条知识', [view.coverage.knowledgeTotal]))
  if (view.coverage.ontologyLinkedKnowledgeTotal > 0) {
    parts.push(t('{0} 条已关联本体', [view.coverage.ontologyLinkedKnowledgeTotal]))
  }
  return parts
}

/** 需要提醒用户的缺口（空数组表示没有口径差异要解释）。 */
export function documentCoverageNotices(view) {
  if (!view || !view.found) return []
  const notices = []
  if (view.coverage.uncitedChunkTotal > 0) {
    notices.push(t('{0} 个分片还没有产出任何知识，可在「未产出」里逐条确认。', [view.coverage.uncitedChunkTotal]))
  }
  if (view.coverage.evidenceWithoutChunkLink > 0) {
    notices.push(
      t('{0} 条依据没有分片定位（占 {1} 条），这些知识的出处只能追溯到资料级。', [view.coverage.evidenceWithoutChunkLink, view.coverage.evidenceTotal]),
    )
  }
  return notices
}

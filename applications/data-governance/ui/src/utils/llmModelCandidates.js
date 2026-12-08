/**
 * 模型候选池的纯函数（可单测）。
 *
 * 背景（2026-10-08 大模型分层）：通用大模型可以配置**多条不同地址 + 不同密钥**的档案，
 * 用户在 AI 对话框底部的模型切换器里挑一个给本会话用。由此带来两件事：
 * - 候选可能很多 → 候选数超过阈值时在下拉里给搜索框（纯过滤逻辑放这里）；
 * - 候选卡片上的端点只能给**主机名**（`endpoint_host`）：普通用户的载荷里**没有**
 *   `base_url`，展示时必须优先 `endpoint_host`，不能因此显示 undefined。
 */

/** 候选多于此数才在下拉里给搜索框（≤4 条时直接列出来比搜索更快）。 */
export const LLM_CANDIDATE_SEARCH_THRESHOLD = 4

/** 是否需要给候选列表配一个搜索框。 */
export function shouldShowLlmCandidateSearch(candidates = []) {
  return Array.isArray(candidates) && candidates.length > LLM_CANDIDATE_SEARCH_THRESHOLD
}

/** 一个候选的搜索文本：label / model_name / endpoint_host（小写、去空白）。 */
export function candidateSearchText(candidate = {}) {
  return [candidate?.label, candidate?.model_name, candidate?.endpoint_host]
    .map(value => String(value ?? '').trim().toLowerCase())
    .filter(Boolean)
    .join(' ')
}

/**
 * 按关键字过滤候选：匹配 `label` / `model_name` / `endpoint_host`（大小写不敏感）。
 * 关键字为空或纯空白时原样返回（不复制、不排序，保持后端给的"生效在前"顺序）。
 */
export function filterLlmModelCandidates(candidates = [], query = '') {
  const list = Array.isArray(candidates) ? candidates : []
  const keyword = String(query ?? '').trim().toLowerCase()
  if (!keyword) return list
  return list.filter(candidate => candidateSearchText(candidate).includes(keyword))
}

/**
 * 端点展示文本：优先 `endpoint_host`（普通用户只有它），拿不到才退回完整 `base_url`。
 * 两者都缺失时返回空串，调用方自己决定显示 `—`。
 */
export function resolveEndpointLabel(source = {}) {
  const host = String(source?.endpoint_host ?? '').trim()
  if (host) return host
  return String(source?.base_url ?? '').trim()
}

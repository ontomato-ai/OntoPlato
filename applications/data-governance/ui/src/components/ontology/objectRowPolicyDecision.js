/**
 * 「对象生成方式」（`identity_rule.row_policy`）的**判定规则（纯函数）**。
 *
 * 用户 2026-10-10 拍板的口径：
 * - **尽量不要让用户选**：能由数据判定的一律由平台判定并锁定；
 * - 只有确实是"业务意图"的决策点才让用户选，且必须给出**依据（数据）、区别、用途与影响**；
 * - 没有依据的"拍脑袋选择"不提供（先点「校验身份样本」拿到数据）。
 *
 * 依据来自身份样本校验结论（`identity_rule.sample_validation` / `formData.identity_validation`）：
 * 同一身份在样本里逐行唯一 ⇒ 逐行对象；出现重复身份 ⇒ 该对象多半是"去重维"，
 * 此时才把选择权交给用户（因为也可能是身份字段选错了，需要人判断）。
 *
 * 取值：
 * - `per_row`（默认）：每行一个身份，身份必须逐行唯一；目标端对象数 = 行数。
 * - `distinct_by_identity`：**去重维对象**；物化时按身份收敛为一行；目标端对象数 = 身份数。
 */

export const ROW_POLICY_PER_ROW = 'per_row'
export const ROW_POLICY_DISTINCT = 'distinct_by_identity'

/** 唯一率判定容差（与弹框里标签配色的 99.9% 同口径）。 */
export const UNIQUE_RATE_TOLERANCE = 99.9

/** 归一化任意输入为合法取值（缺省/非法一律 per_row，与后端默认一致）。 */
export function normalizeRowPolicy(value) {
  const text = String(value ?? '').trim().toLowerCase()
  if (text === ROW_POLICY_DISTINCT) return ROW_POLICY_DISTINCT
  // 2026-11-04：后端/AI 建模会把去重维写成 strategy=distinct_values（等价写法），
  // 这里同步识别，否则前端会把已经按身份去重的对象显示成「逐行对象」。
  if (ROW_POLICY_DISTINCT_MARKERS.has(text)) return ROW_POLICY_DISTINCT
  return ROW_POLICY_PER_ROW
}

/** 与后端 `DISTINCT_ROW_POLICY_MARKERS` 同口径的等价写法。 */
export const ROW_POLICY_DISTINCT_MARKERS = new Set([
  ROW_POLICY_DISTINCT,
  'distinct_values',
  'distinct',
  'dedupe',
  'deduplicated',
  'dedupe_by_identity',
])

/**
 * 从校验结论里取出可展示、可判定的指标（缺字段一律不猜）。
 * 兼容后端两种命名（snake_case 与 camelCase）。
 */
export function readRowPolicyEvidence(validation) {
  const source = validation && typeof validation === 'object' ? validation : null
  if (!source) return null
  const metrics = source.metrics && typeof source.metrics === 'object' ? source.metrics : {}
  const scanned = Number(metrics.scanned_row_count ?? metrics.scannedRowCount ?? 0)
  const nonEmpty = Number(metrics.non_empty_identity_count ?? metrics.nonEmptyIdentityCount ?? 0)
  const distinct = Number(metrics.distinct_identity_count ?? metrics.distinctIdentityCount ?? 0)
  const empty = Number(metrics.empty_identity_count ?? metrics.emptyIdentityCount ?? 0)
  // 没扫到行、也没有非空身份 ⇒ 视为"没有可用依据"，不要编出 0% 唯一率
  if (!(scanned > 0) && !(nonEmpty > 0)) return null
  return {
    scanned,
    nonEmpty,
    distinct,
    empty,
    uniqueRate: nonEmpty > 0 ? (distinct / nonEmpty) * 100 : null,
    emptyRate: scanned > 0 ? (empty / scanned) * 100 : 0,
  }
}

/**
 * 判定「对象生成方式」该怎么呈现、能不能改。
 *
 * @param {object} input
 * @param {object|null} input.evidence 归一化后的样本指标（`readRowPolicyEvidence` 的返回值）
 * @param {boolean} input.validationAttempted 是否已经跑过样本校验（跑过但没样本 ⇒ 允许人工判断）
 * @param {string} input.current 当前已存/已选值
 * @returns {{
 *   recommended: string,
 *   effective: string,
 *   mode: 'locked'|'selectable',
 *   basis: 'unique_in_sample'|'duplicated_in_sample'|'no_sample_available'|'not_validated',
 *   metrics: object|null,
 *   reasonCode: string,
 * }}
 */
export function resolveRowPolicyDecision({ evidence = null, validationAttempted = false, current = ROW_POLICY_PER_ROW } = {}) {
  const stored = normalizeRowPolicy(current)
  if (evidence && evidence.uniqueRate !== null) {
    if (evidence.uniqueRate >= UNIQUE_RATE_TOLERANCE) {
      return {
        recommended: ROW_POLICY_PER_ROW,
        effective: ROW_POLICY_PER_ROW,
        mode: 'locked',
        basis: 'unique_in_sample',
        metrics: evidence,
        reasonCode: 'unique_in_sample',
      }
    }
    return {
      recommended: ROW_POLICY_DISTINCT,
      effective: stored,
      mode: 'selectable',
      basis: 'duplicated_in_sample',
      metrics: evidence,
      reasonCode: 'duplicated_in_sample',
    }
  }
  if (validationAttempted) {
    // 校验跑过但没有可用样本（源不可采样/受控样本为空）⇒ 只能靠人判断，但要明说"无数据依据"
    return {
      recommended: ROW_POLICY_PER_ROW,
      effective: stored,
      mode: 'selectable',
      basis: 'no_sample_available',
      metrics: null,
      reasonCode: 'no_sample_available',
    }
  }
  // 还没校验：不提供无依据的手工选择；保持当前已存值（不做静默翻转），并引导去校验
  return {
    recommended: ROW_POLICY_PER_ROW,
    effective: stored,
    mode: 'locked',
    basis: 'not_validated',
    metrics: null,
    reasonCode: 'not_validated',
  }
}

/**
 * 依据数据判定结果，算出应当写回 `identity_rule.row_policy` 的值。
 *
 * - 唯一率 100%：平台自己选中「逐行对象」（锁定，写回 per_row）；
 * - 唯一率 <100%：**预选推荐值**「去重维对象」，但用户可改 ⇒ 只有用户没手动覆盖时才写回；
 * - 无依据：返回 null（不写，保持现状，等校验）。
 */
export function recommendedRowPolicyPatch(decision, { manualOverride = false } = {}) {
  if (!decision) return null
  // 逐行唯一：平台自己判定（锁定）⇒ 直接写回 per_row
  if (decision.basis === 'unique_in_sample') return ROW_POLICY_PER_ROW
  // 身份重复：预选推荐值，但用户手动改过就不再覆盖
  if (decision.basis === 'duplicated_in_sample') {
    return manualOverride ? null : normalizeRowPolicy(decision.recommended)
  }
  // 没校验 / 没有可用样本：**不写**（保持现状，等依据）
  return null
}

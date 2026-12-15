/**
 * 切换关系「关系数据来源」时对表单状态的处理（纯函数，2026-10-10 用户报的回归）。
 *
 * 用户原话：「当从按来源数据生成切换到只写语义时，再切回来时，需要回填人家已经填过的，而不是空白」。
 * 老实现切到「只写语义」时会把 `relationship_rule / source_field_refs / source_fields / source_table`
 * 全部清空，于是切回来是一条空白连接行——用户白填一遍。这里只动**状态**，来源配置一律保留；
 * 真正要落库时由 `handleOk` 按契约清空（`semantic_only` 关系不允许带 relationship_rule）。
 *
 * 状态也要能来回切：离开 source_backed 时把当时的状态（已验证 / 已阻断 / 需复核 / 待配置）暂存，
 * 切回来还原，避免「验证过 → 切语义 → 切回来」把已验证降级成待配置。
 */

/** source_backed 关系可能处于的状态（not_required 属于只写语义，不在其中） */
export const SOURCE_BACKED_STATUSES = ['pending', 'validated', 'blocked', 'stale']

/** 只写语义时的状态 */
export const SEMANTIC_ONLY_STATUS = 'not_required'

/**
 * 就地更新 `formData.materialization_status`，并返回新的「暂存状态」。
 * @param {object} formData 关系表单（会就地改 `materialization_status`，**不会**动来源配置字段）
 * @param {string} stashedStatus 上一次离开 source_backed 时暂存的状态
 * @returns {{ stashedStatus: string }}
 */
export function switchMaterializationMode(formData, stashedStatus = '') {
  if (String(formData?.materialization_mode || '') === 'source_backed') {
    formData.materialization_status = SOURCE_BACKED_STATUSES.includes(stashedStatus) ? stashedStatus : 'pending'
    return { stashedStatus: '' }
  }
  const previous = SOURCE_BACKED_STATUSES.includes(formData?.materialization_status)
    ? formData.materialization_status
    : 'pending'
  formData.materialization_status = SEMANTIC_ONLY_STATUS
  return { stashedStatus: previous }
}

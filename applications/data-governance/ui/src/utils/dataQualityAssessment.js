const rawFlag = import.meta.env?.VITE_DATA_QUALITY_ASSESSMENT_ENABLED

/**
 * Temporarily disable the formal data-quality assessment feature.
 *
 * The backend enforces the same gate; this flag only removes page and tool
 * entry points so users do not trigger an action that can only return 503.
 */
export const DATA_QUALITY_ASSESSMENT_ENABLED =
  rawFlag == null || String(rawFlag).trim() === ''
    ? true
    : String(rawFlag).trim().toLowerCase() === 'true'

export const DATA_QUALITY_ASSESSMENT_DISABLED_MESSAGE =
  '数据质量评估功能已临时关闭，当前不会生成新的评估报告。'

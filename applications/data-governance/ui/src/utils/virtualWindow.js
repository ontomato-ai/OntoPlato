/**
 * 列表窗口化（虚拟滚动）的纯计算——只算"该渲染哪一段"，不碰 DOM，便于回归。
 *
 * 用户 2026-10-16：会话列表要虚拟滚动（几百上千条会话时不能全量渲染）。
 * 口径：
 *   · 行高固定（`.conv-item` 由 CSS 固定为 ROW_HEIGHT，避免动态测量带来的抖动）；
 *   · 上下各多渲染 `overscan` 行，滚动时不会出现空白（用户滚动惯性下也够用）；
 *   · `total` 小于阈值时调用方**不应**启用窗口化（保持普通渲染，行为零变化）。
 */
export const CONVERSATION_ROW_HEIGHT = 36
export const VIRTUAL_OVERSCAN = 8
/** 超过这个条数才启用窗口化（小列表保持原样，避免"为优化而改行为"）。 */
export const VIRTUAL_THRESHOLD = 60

export function computeVirtualWindow({
  scrollTop = 0,
  viewportHeight = 0,
  rowHeight = CONVERSATION_ROW_HEIGHT,
  total = 0,
  overscan = VIRTUAL_OVERSCAN,
} = {}) {
  const rows = Math.max(0, Math.floor(Number(total) || 0))
  const row = Math.max(1, Number(rowHeight) || CONVERSATION_ROW_HEIGHT)
  const height = Math.max(0, Number(viewportHeight) || 0)
  const top = Math.max(0, Number(scrollTop) || 0)
  if (!rows) return { start: 0, end: 0, offsetY: 0, totalHeight: 0 }
  const first = Math.floor(top / row)
  const visible = Math.ceil(height / row) + 1
  // 越界（滚动位置超过内容高度，例如内容被过滤后变短）时夹到"最后一屏"，保证 start < end 且不出现空白。
  const maxFirst = Math.max(0, rows - visible)
  const anchor = Math.min(first, maxFirst)
  const start = Math.max(0, anchor - Math.max(0, Math.floor(Number(overscan) || 0)))
  const end = Math.min(rows, anchor + visible + Math.max(0, Math.floor(Number(overscan) || 0)))
  return {
    start,
    end,
    offsetY: start * row,
    totalHeight: rows * row,
  }
}

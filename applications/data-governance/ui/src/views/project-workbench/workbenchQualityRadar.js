/**
 * 质量/健康度雷达图（蛛网图）纯几何计算 —— 唯一口径。
 *
 * 背景（2026-10-14）：工作台里原本已有一张「数据来源六维质量雷达图」，实现在
 * `WorkbenchInspectorPanel.vue` 内部（`qualityRadarPolygon` 等 5 个函数）。用户希望在
 * 发布检查左栏「建模健康度」下面也能看到同一张蛛网图，因此把**纯几何计算**抽到这里，
 * 供两边共用；`WorkbenchInspectorPanel.vue` 那 5 个函数行为保持不变，尚未改为 import
 * （已在 `docs/lessons/linked-changes.md` 登记：改动雷达几何时必须同步这两处）。
 *
 * 入参统一为 `[{ label, score }]`（最多 6 维，与雷达图的六个轴一致）。
 */

const RADAR_SIZE = 180
const RADAR_CENTER = 90
const RADAR_RADIUS = 66

function normalizeScore(value) {
  const numeric = Number(value)
  if (!Number.isFinite(numeric)) return 0
  return Math.max(0, Math.min(100, Math.round(numeric)))
}

/** 取前 6 维（雷达图最多六个轴）。 */
export function radarDimensions(dimensions = []) {
  return (Array.isArray(dimensions) ? dimensions : []).slice(0, 6).map(item => ({
    label: String(item?.label || item?.key || '').trim(),
    score: normalizeScore(item?.score),
  }))
}

/** 第 index 个轴上的点；`fixedScore` 用于画网格圈（100 = 最外圈）。 */
export function radarPoint(index, total, score = 100, radius = RADAR_RADIUS) {
  const angle = (-90 + (360 / Math.max(total, 1)) * index) * Math.PI / 180
  const distance = radius * (normalizeScore(score) / 100)
  return {
    x: Number((RADAR_CENTER + Math.cos(angle) * distance).toFixed(2)),
    y: Number((RADAR_CENTER + Math.sin(angle) * distance).toFixed(2)),
  }
}

/** 数据多边形（`fixedScore` 传 20/40/60/80/100 时即网格圈）。 */
export function radarPolygon(dimensions = [], fixedScore = null) {
  const rows = radarDimensions(dimensions)
  return rows
    .map((dimension, index) => {
      const point = radarPoint(index, rows.length, fixedScore ?? dimension.score)
      return `${point.x},${point.y}`
    })
    .join(' ')
}

/** 每个维度的实际取值点（画圆点用）。 */
export function radarValuePoints(dimensions = []) {
  const rows = radarDimensions(dimensions)
  return rows.map((dimension, index) => ({
    ...radarPoint(index, rows.length, dimension.score),
    label: dimension.label,
  }))
}

/** 每个轴的端点（画轴线用）。 */
export function radarAxisPoints(dimensions = []) {
  const rows = radarDimensions(dimensions)
  return rows.map((dimension, index) => ({
    ...radarPoint(index, rows.length, 100),
    label: dimension.label,
  }))
}

/** 每个维度的标签锚点（略微外扩，避免压住图形）。 */
export function radarLabelPoints(dimensions = []) {
  const rows = radarDimensions(dimensions)
  return rows.map((dimension, index) => ({
    ...radarPoint(index, rows.length, 100, RADAR_RADIUS + 12),
    label: dimension.label,
  }))
}

export const RADAR_VIEWBOX = `0 0 ${RADAR_SIZE} ${RADAR_SIZE}`
export const RADAR_GRID_LEVELS = [20, 40, 60, 80, 100]

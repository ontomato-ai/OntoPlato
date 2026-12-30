/**
 * 星云画布的**视图换算**（纯函数，左右两侧共用；单测在 `frontend/tests/nebulaViewport.test.js`）。
 *
 * 为什么单独成文件（用户 2026-10-10 十四次反馈：统一两个本体视图的视图基建）：
 *  - 画布左右两个 pane 各有一份"缩放/平移/适配/框选"逻辑，长期各写各的；
 *  - 这些坑**当天连踩三次**都出在"世界坐标 vs 屏幕像素"上：
 *    收起态标签 `max-width` 写死世界像素被截成一个字、表上来源标签同样的问题、
 *    数据来源标注抬出包围盒被"装下全部"裁掉；
 *  - 抽成纯函数之后这些换算只有一处、且可以被单测锁住。
 *
 * 约定：`view = { zoom: number, pan: { x, y } }`；世界坐标 → 屏幕坐标是
 * `screen = world * zoom + pan`（与 `transform: translate(pan) scale(zoom)` +
 * `transform-origin: 0 0` 完全一致，改这里必须同步画布 CSS）。
 */

export const NEBULA_MIN_ZOOM = 0.22
export const NEBULA_FIT_MIN_ZOOM = 0.28
export const NEBULA_MAX_ZOOM = 1.8

export function clampZoom(zoom, { min = NEBULA_MIN_ZOOM, max = NEBULA_MAX_ZOOM } = {}) {
  const value = Number(zoom)
  if (!Number.isFinite(value)) return 1
  return Math.min(max, Math.max(min, value))
}

/** 缓动：1-(1-t)^3（与画布原来的手感一致，别再换别的曲线）。 */
export function easeOutCubic(t) {
  const clamped = Math.min(1, Math.max(0, Number(t) || 0))
  return 1 - (1 - clamped) ** 3
}

/** 视图插值（t 已经过缓动）。 */
export function lerpView(from, to, t) {
  const a = from || { zoom: 1, pan: { x: 0, y: 0 } }
  const b = to || a
  return {
    zoom: a.zoom + (b.zoom - a.zoom) * t,
    pan: {
      x: a.pan.x + (b.pan.x - a.pan.x) * t,
      y: a.pan.y + (b.pan.y - a.pan.y) * t,
    },
  }
}

export function screenToWorld(view, point = {}) {
  const zoom = clampZoom(view?.zoom ?? 1)
  const pan = view?.pan || { x: 0, y: 0 }
  return { x: (point.x - pan.x) / zoom, y: (point.y - pan.y) / zoom }
}

export function worldToScreen(view, point = {}) {
  const zoom = clampZoom(view?.zoom ?? 1)
  const pan = view?.pan || { x: 0, y: 0 }
  return { x: point.x * zoom + pan.x, y: point.y * zoom + pan.y }
}

/**
 * 以屏幕上某个锚点为中心缩放：锚点对应的**世界点保持不动**。
 * 工具栏 ＋/－、滚轮缩放都走它（滚轮传鼠标位置，工具栏传视口中心）。
 * `limits` 用于个别入口放宽/收紧范围（滚轮的下限是 0.05，工具栏是 0.22）。
 */
export function zoomAround(view, factor, viewport = {}, anchor = null, limits = {}) {
  const current = { zoom: clampZoom(view?.zoom ?? 1, limits), pan: view?.pan || { x: 0, y: 0 } }
  const width = Number(viewport.width) || 800
  const height = Number(viewport.height) || 600
  const point = anchor || { x: width / 2, y: height / 2 }
  const world = screenToWorld(current, point)
  const nextZoom = clampZoom(current.zoom * Number(factor || 1), limits)
  return { zoom: nextZoom, pan: { x: point.x - world.x * nextZoom, y: point.y - world.y * nextZoom } }
}

/**
 * 「装下全部」：把世界包围盒放进视口，留 `inset` 边距，左上角再留 `offsetX/offsetY`。
 * `minZoom/maxZoom` 与画布原来的口径一致（默认下限 0.28、上限 1）。
 */
export function fitView({
  bounds = {},
  viewport = {},
  inset = 70,
  offsetX = 36,
  offsetY = 30,
  minZoom = NEBULA_FIT_MIN_ZOOM,
  maxZoom = 1,
  minContentWidth = 240,
  minContentHeight = 200,
} = {}) {
  const viewportWidth = (Number(viewport.width) || 1000) - inset
  const viewportHeight = (Number(viewport.height) || 600) - inset
  const contentWidth = Math.max(minContentWidth, (bounds.maxX || 0) - (bounds.minX || 0))
  const contentHeight = Math.max(minContentHeight, (bounds.maxY || 0) - (bounds.minY || 0))
  const zoom = Math.min(maxZoom, Math.max(minZoom, Math.min(viewportWidth / contentWidth, viewportHeight / contentHeight)))
  return {
    zoom,
    pan: { x: offsetX - (bounds.minX || 0) * zoom, y: offsetY - (bounds.minY || 0) * zoom },
  }
}

/** 把某个包围盒居中放大到视口（双击气泡 / 聚焦选中项）。 */
export function focusBoundsView({
  bounds = {},
  viewport = {},
  inset = 120,
  offset = 60,
  minZoom = 0.4,
  maxZoom = 1.6,
  minWidth = 40,
  minHeight = 30,
} = {}) {
  const viewportWidth = (Number(viewport.width) || 800) - inset
  const viewportHeight = (Number(viewport.height) || 600) - inset
  const width = Math.max(minWidth, (bounds.maxX || 0) - (bounds.minX || 0))
  const height = Math.max(minHeight, (bounds.maxY || 0) - (bounds.minY || 0))
  const zoom = Math.min(maxZoom, Math.max(minZoom, Math.min(viewportWidth / width, viewportHeight / height)))
  return { zoom, pan: { x: offset - (bounds.minX || 0) * zoom, y: offset - (bounds.minY || 0) * zoom } }
}

/** 框选矩形：两个屏幕点 → 归一化矩形（宽高取绝对值，支持任意方向拖）。 */
export function rectFromPoints(a = {}, b = {}) {
  const x = Math.min(Number(a.x) || 0, Number(b.x) || 0)
  const y = Math.min(Number(a.y) || 0, Number(b.y) || 0)
  return { x, y, width: Math.abs((Number(b.x) || 0) - (Number(a.x) || 0)), height: Math.abs((Number(b.y) || 0) - (Number(a.y) || 0)) }
}

/** 一次性把视图设为"装下某个世界包围盒"（拖拽惯性/滚轮以外的键盘与双击都走它）。 */
export function viewForBounds(bounds, viewport, options = {}) {
  return fitView({ bounds, viewport, ...options })
}

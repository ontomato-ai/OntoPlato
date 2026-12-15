/**
 * 文件摄取计划全局事件：上传入口只广播“这个文件需要确认 plan”，
 * 由 ProjectWorkbench 统一挂载 FileIntakePlanModal 展示。
 */
const EVENT_NAME = 'datagov:file-intake-plan-request'

export function requestFileIntakePlan(detail) {
  if (typeof window === 'undefined' || !detail?.fileId) return
  window.dispatchEvent(new CustomEvent(EVENT_NAME, { detail }))
}

export function onFileIntakePlanRequest(handler) {
  if (typeof window === 'undefined') return () => {}
  const listener = (event) => handler(event.detail || {})
  window.addEventListener(EVENT_NAME, listener)
  return () => window.removeEventListener(EVENT_NAME, listener)
}

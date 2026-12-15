import api from '@/api'
import { selectLatestOntologyModel } from '@/utils/ontologyModelSelection.js'

/**
 * 项目级导出（用户 2026-10-19）：导出入口从「本体模型面板右上角」下移到**项目列表每行**，
 * 所以这里提供"按项目而不是按当前已加载本体"的导出能力 —— 先解析该项目最新的本体，
 * 再调既有的导出接口。
 *
 * 口径：
 * - 一个项目可能有多个本体模型，项目级导出统一取**最近更新的那个**（与工作台默认选中的一致）；
 * - 项目还没有本体模型时返回 null，由调用方给出可见提示（不要把 404 当成功下载）。
 */

/** 解析项目当前用于导出的本体（最近更新优先），没有则返回 null。 */
export async function resolveLatestProjectOntology(projectId) {
  const pid = Number(projectId || 0)
  if (!pid) return null
  const response = await api.ontology.listModels(pid, {}, { silentError: true })
  const models = Array.isArray(response) ? response : (Array.isArray(response?.data) ? response.data : [])
  const latest = selectLatestOntologyModel(models)
  if (!latest) return null
  return {
    id: Number(latest.id || latest.ontology_id || 0) || 0,
    namespace: String(latest.namespace || '').trim(),
    name: String(latest.name || latest.display_name || '').trim(),
  }
}

const EXPORT_EXTENSIONS = { zip: 'zip', json: 'json', xlsx: 'xlsx' }

function triggerBlobDownload(blob, filename) {
  const value = blob instanceof Blob ? blob : new Blob([blob])
  const url = URL.createObjectURL(value)
  const link = document.createElement('a')
  link.href = url
  link.download = filename
  document.body.appendChild(link)
  link.click()
  link.remove()
  // 延迟 revoke，避免大文件下载被过早释放的 blob URL 中断
  setTimeout(() => URL.revokeObjectURL(url), 1000)
}

/**
 * 导出项目本体定义（zip/json/xlsx）并触发浏览器下载。
 * @returns {Promise<{ontology: object, format: string}>}
 * @throws Error('NO_ONTOLOGY') 项目还没有本体模型
 */
export async function downloadProjectOntologyExport(projectId, format = 'zip') {
  const normalizedFormat = EXPORT_EXTENSIONS[format] ? format : 'zip'
  const ontology = await resolveLatestProjectOntology(projectId)
  if (!ontology?.id) throw new Error('NO_ONTOLOGY')
  const blob = await api.ontology.exportOntology(Number(projectId), ontology.id, normalizedFormat)
  const namespace = String(ontology.namespace || '').trim() || 'ontology'
  triggerBlobDownload(blob, `${namespace}-${ontology.id}-ontology.${EXPORT_EXTENSIONS[normalizedFormat]}`)
  return { ontology, format: normalizedFormat }
}

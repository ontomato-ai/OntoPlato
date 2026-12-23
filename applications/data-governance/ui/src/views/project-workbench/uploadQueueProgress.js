/**
 * 多文件上传队列的总体进度计算（纯函数，便于单测）。
 *
 * 背景（2026-10-14 用户反馈）：上传弹框原来只显示"当前这个文件"的进度，
 * 一次选很多文件时看不出整体还剩多少；而且只要其中一个文件失败（例如 0 字节空文件 →
 * 后端 400「上传文件不能为空」），整批就中断，用户只看到一句没有文件名的报错。
 *
 * 这里把"队列 → 总体进度"的口径集中成纯函数：弹框只渲染结果，动作层只上报事实，
 * 便于单测与跨入口复用（数据来源上传 / 文档上传都用同一套）。
 */
import { t } from '@/i18n'


export const UPLOAD_ITEM_STATUS = {
  QUEUED: 'queued',
  UPLOADING: 'uploading',
  UPLOADED: 'uploaded',
  FAILED: 'failed',
}

function toSize(value) {
  const size = Number(value)
  return Number.isFinite(size) && size > 0 ? size : 0
}

function toUid(value) {
  return value === undefined || value === null ? '' : String(value)
}

/** 0 字节文件：平台侧会拒绝（`save_upload_stream` 读到 0 字节 → 400 上传文件不能为空），
 *  所以要在上传前就挑出来明确告知，而不是等后端报一句没有文件名的错。 */
export function findZeroByteItems(items = []) {
  return (Array.isArray(items) ? items : []).filter(item => toSize(item?.size) <= 0)
}

/**
 * 汇总队列总体进度。
 *
 * @param {object} input
 * @param {Array} input.items            队列（[{uid, name, size}]，顺序即上传顺序）
 * @param {string} input.currentUid      当前正在上传的文件 uid
 * @param {number} input.currentLoaded   当前文件已传字节
 * @param {number} input.currentPercent  当前文件自身百分比（0-100）
 * @param {Array} input.completedUids    已成功上传的 uid
 * @param {Array} input.failed           失败项（[{uid, name, error}]）
 * @returns 总体计数、字节口径百分比、是否结束等
 */
export function summarizeUploadQueue({
  items = [],
  currentUid = '',
  currentLoaded = 0,
  currentPercent = 0,
  completedUids = [],
  failed = [],
} = {}) {
  const queue = Array.isArray(items) ? items : []
  const doneUids = new Set((Array.isArray(completedUids) ? completedUids : []).map(toUid))
  const failedList = Array.isArray(failed) ? failed : []
  const failedUids = new Set(failedList.map(item => toUid(item?.uid)))
  const activeUid = toUid(currentUid)

  const totalBytes = queue.reduce((sum, item) => sum + toSize(item?.size), 0)
  let loadedBytes = 0
  let currentIndex = 0
  let currentName = ''
  for (const [index, item] of queue.entries()) {
    const uid = toUid(item?.uid)
    if (uid === activeUid) {
      currentIndex = index + 1
      currentName = String(item?.name || '')
    }
    if (failedUids.has(uid)) continue
    if (doneUids.has(uid)) {
      loadedBytes += toSize(item?.size)
      continue
    }
    if (uid === activeUid) {
      const size = toSize(item?.size)
      const loaded = Math.max(0, Number(currentLoaded) || 0)
      loadedBytes += size > 0 ? Math.min(loaded, size) : loaded
    }
  }

  const totalCount = queue.length
  const completedCount = queue.filter(item => doneUids.has(toUid(item?.uid))).length
  const failedCount = queue.filter(item => failedUids.has(toUid(item?.uid))).length
  const uploadingCount = activeUid && !doneUids.has(activeUid) && !failedUids.has(activeUid) ? 1 : 0
  const queuedCount = Math.max(0, totalCount - completedCount - failedCount - uploadingCount)
  const isSettled = totalCount > 0 && completedCount + failedCount >= totalCount

  // 两个口径，各有各的用途：
  // - transferredPercent：纯字节口径（真实传输了多少），用于"已传 12MB / 30MB"这类事实展示；
  // - overallPercent：**处理完成度**——批处理结束时就是 100%（有失败也结束），
  //   失败通过 failedCount/hasFailures 单独表达。否则会出现"进度卡在 80% 但明明已经跑完"的困惑。
  // 全部是 0 字节的异常队列退化为按文件数算，保证进度条不会永远停在 0%。
  const transferredPercent = totalBytes > 0
    ? Math.round((Math.min(loadedBytes, totalBytes) / totalBytes) * 100)
    : (totalCount > 0 ? Math.round((completedCount / totalCount) * 100) : 0)
  const countPercent = totalCount > 0
    ? Math.round(((completedCount + failedCount) / totalCount) * 100)
    : 0
  const rawPercent = isSettled ? 100 : (totalBytes > 0 ? transferredPercent : countPercent)

  return {
    totalCount,
    completedCount,
    failedCount,
    uploadingCount,
    queuedCount,
    loadedBytes,
    totalBytes,
    overallPercent: Math.max(0, Math.min(100, rawPercent)),
    transferredPercent: Math.max(0, Math.min(100, transferredPercent)),
    currentIndex,
    currentName,
    currentPercent: Math.max(0, Math.min(100, Math.round(Number(currentPercent) || 0))),
    failures: failedList.slice(),
    isSettled,
    hasFailures: failedCount > 0,
  }
}

/** 失败提示文案用：最多列前 N 个文件名，避免一次弹一长串。 */
export function formatUploadFailureNames(failed = [], limit = 3) {
  const names = (Array.isArray(failed) ? failed : [])
    .map(item => String(item?.name || '').trim())
    .filter(Boolean)
  if (!names.length) return ''
  const shown = names.slice(0, limit).join('、')
  return names.length > limit ? t('{0} 等 {1} 个文件', [shown, names.length]) : shown
}

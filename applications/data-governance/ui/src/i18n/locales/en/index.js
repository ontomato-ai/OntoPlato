/**
 * 语言包聚合入口：把本语言目录下的所有 JSON 域文件拍平成一张扁表。
 *
 * 约定：本目录下每个 `<domain>.json` 都是一张 `{ "中文原文": "译文" }` 的扁表；
 * 域划分只为了文件可读与便于翻译协作，运行时无差别合并。
 * 新增域文件不需要改这里（glob 自动收集）。
 */
const modules = import.meta.glob('./*.json', { eager: true, import: 'default' })

const merged = {}

for (const [file, messages] of Object.entries(modules)) {
  if (!messages || typeof messages !== 'object') continue
  for (const [key, value] of Object.entries(messages)) {
    if (typeof value !== 'string' || !value) continue
    // 同一 key 出现在多个域时以先加载的为准，只补空缺，避免互相覆盖
    if (merged[key] === undefined) merged[key] = value
  }
}

export default merged

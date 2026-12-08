/**
 * 语言包聚合入口：把本语言目录下的所有 JSON 域文件拍平成一张扁表。
 * 由 scripts/i18n/sync-locales.mjs 生成，请勿手工改动结构。
 */
const modules = import.meta.glob('./*.json', { eager: true, import: 'default' })

const merged = {}

for (const messages of Object.values(modules)) {
  if (!messages || typeof messages !== 'object') continue
  for (const [key, value] of Object.entries(messages)) {
    if (typeof value !== 'string' || !value) continue
    if (merged[key] === undefined) merged[key] = value
  }
}

export default merged

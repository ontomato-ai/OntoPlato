#!/usr/bin/env node
/**
 * 语言包同步脚本（多语言体系的事实源工具）
 *
 * 做什么：
 *   1. 扫描 `frontend/src` 里所有 `t('…')` / `$t('…')`，得到 key 清单（key = 简体中文原文）；
 *   2. 按来源文件把每个 key 归到一个「域」，让语言包文件可读、可分工翻译；
 *   3. 把语言包目录里已经不存在于源码的 key 清理掉（防语言包腐化）；
 *   4. 生成 `output/i18n/keys.json` 清单（含域、占位符、来源文件），供翻译与核查使用。
 *
 * 用法：
 *   node scripts/i18n/sync-locales.mjs             # 同步（会改写语言包文件）
 *   node scripts/i18n/sync-locales.mjs --check     # 只检查不落盘，有孤儿/缺失就非零退出
 *   node scripts/i18n/sync-locales.mjs --traditional   # 顺带用 OpenCC 生成繁体中文缺失译文
 *
 * 注意：语言包文件里**只保存已翻译的条目**，缺失即「未翻译」，
 * 由 `check.mjs` 统计覆盖率，不用空字符串占位，避免几万行空值污染 diff。
 */
import { readFileSync, writeFileSync, readdirSync, statSync, mkdirSync, existsSync, rmSync } from 'node:fs'
import { dirname, join, relative, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'
import { scanFileKeys, extractPlaceholders } from './lib/scan.mjs'

const __dirname = dirname(fileURLToPath(import.meta.url))
const FRONTEND_ROOT = resolve(__dirname, '../..')
const SRC_ROOT = join(FRONTEND_ROOT, 'src')
const LOCALES_ROOT = join(SRC_ROOT, 'i18n', 'locales')
const OUTPUT_DIR = join(FRONTEND_ROOT, 'output', 'i18n')

/** 与 localeLoaders 保持一致（新增语言时两处都要改；check.mjs 会比对） */
const LOCALE_CODES = ['zh-CN', 'zh-TW', 'en', 'fr', 'ja', 'de']

const args = process.argv.slice(2)
const checkOnly = args.includes('--check')
const withTraditional = args.includes('--traditional')

/**
 * 扫描时排除的路径。
 * 只排除**语言包目录**：`src/i18n/index.js` 等运行时文件里也会调用 `t()`
 * （例如浏览器标签标题），排除整个 `src/i18n/` 会让这些 key 进不了清单。
 */
const EXCLUDE_PATTERNS = [/^src\/i18n\/locales\//, /^src\/content\//, /\/node_modules\//]

function collectFiles(dir, out = []) {
  for (const entry of readdirSync(dir)) {
    const full = join(dir, entry)
    const info = statSync(full)
    if (info.isDirectory()) {
      collectFiles(full, out)
      continue
    }
    if (!/\.(vue|js|ts|jsx|tsx)$/.test(entry) || /\.d\.ts$/.test(entry)) continue
    out.push(full)
  }
  return out
}

/** 源文件路径 → 语言包域文件名 */
export function resolveDomain(relPath) {
  const path = relPath.replace(/\\/g, '/')
  const parts = path.split('/')
  if (parts[0] !== 'src') return 'common'
  const area = parts[1]
  const second = parts[2] || ''
  const areaWithSub = second && !second.endsWith('.vue') && !second.endsWith('.js') && !second.endsWith('.ts')
    ? `${area}-${second}`
    : area
  const map = {
    'layout': 'layout',
    'layouts': 'layout',
    'router': 'router',
    'stores': 'stores',
    'api': 'api',
    'utils': 'utils',
    'composables': 'utils',
    'types': 'common',
    'views': areaWithSub,
    'components': areaWithSub,
    'modules': areaWithSub,
    'content': 'content',
  }
  const domain = map[area] || area
  return sanitizeDomain(domain)
}

function sanitizeDomain(value) {
  const cleaned = String(value).replace(/\.(vue|js|ts)$/,'').replace(/[^a-zA-Z0-9_-]+/g, '-').replace(/^-+|-+$/g, '')
  return cleaned || 'common'
}

function scanSource() {
  const files = collectFiles(SRC_ROOT)
    .map(full => ({ full, rel: relative(FRONTEND_ROOT, full).replace(/\\/g, '/') }))
    .filter(item => !EXCLUDE_PATTERNS.some(pattern => pattern.test(item.rel)))

  /** key -> { domains: Map<domain, count>, files: Set<string>, placeholders: string[] } */
  const registry = new Map()
  let occurrences = 0

  for (const item of files) {
    const source = readFileSync(item.full, 'utf8')
    if (!source.includes('t(') && !source.includes('$t(') && !source.includes('i18nT(')) continue
    let keys = []
    try {
      keys = scanFileKeys(item.rel, source)
    } catch (error) {
      console.error(`[i18n-sync] 扫描失败：${item.rel} :: ${error.message}`)
      continue
    }
    const domain = resolveDomain(item.rel)
    for (const entry of keys) {
      occurrences += 1
      const record = registry.get(entry.key) || {
        domains: new Map(),
        files: new Set(),
        placeholders: extractPlaceholders(entry.key),
        params: false,
      }
      record.domains.set(domain, (record.domains.get(domain) || 0) + 1)
      if (entry.hasParams) record.params = true
      if (record.files.size < 12) record.files.add(item.rel)
      registry.set(entry.key, record)
    }
  }
  return { registry, occurrences, scannedFiles: files.length }
}

/** 一个 key 落在哪个域文件：跨域太多就进 common，否则取出现次数最多的域 */
function assignDomain(record) {
  const entries = [...record.domains.entries()].sort((a, b) => b[1] - a[1] || a[0].localeCompare(b[0]))
  if (entries.length >= 4) return 'common'
  return entries[0]?.[0] || 'common'
}

function readJson(filePath) {
  if (!existsSync(filePath)) return null
  try {
    return JSON.parse(readFileSync(filePath, 'utf8'))
  } catch (error) {
    console.error(`[i18n-sync] JSON 解析失败：${filePath} :: ${error.message}`)
    return null
  }
}

function writeJson(filePath, data) {
  mkdirSync(dirname(filePath), { recursive: true })
  const sorted = Object.fromEntries(Object.keys(data).sort((a, b) => a.localeCompare(b, 'zh-Hans-CN')).map(key => [key, data[key]]))
  writeFileSync(filePath, `${JSON.stringify(sorted, null, 2)}\n`, 'utf8')
}

async function main() {
  const { registry, occurrences, scannedFiles } = scanSource()
  const assignment = new Map()
  for (const [key, record] of registry) assignment.set(key, assignDomain(record))

  const manifest = {
    generatedAt: new Date().toISOString(),
    scannedFiles,
    keyCount: registry.size,
    occurrences,
    keys: Object.fromEntries([...registry.entries()]
      .map(([key, record]) => [key, {
        domain: assignment.get(key),
        placeholders: record.placeholders,
        params: Boolean(record.params),
        files: [...record.files],
      }])
      .sort((a, b) => a[0].localeCompare(b[0], 'zh-Hans-CN'))),
  }
  mkdirSync(OUTPUT_DIR, { recursive: true })
  writeFileSync(join(OUTPUT_DIR, 'keys.json'), `${JSON.stringify(manifest, null, 2)}\n`, 'utf8')

  const problems = []
  const stats = []

  for (const code of LOCALE_CODES) {
    const dir = join(LOCALES_ROOT, code)
    mkdirSync(dir, { recursive: true })
    const domainFiles = readdirSync(dir).filter(name => name.endsWith('.json'))
    /** 人工审校覆写：单独存放，不参与「按域重组」，永远覆盖机器译文 */
    const overridesRaw = readJson(join(dir, 'overrides.json')) || {}
    /** 读入该语言的全部域文件（overrides.json 不算域文件） */
    const byDomain = new Map()
    for (const name of domainFiles) {
      if (name === 'overrides.json') continue
      const domain = name.replace(/\.json$/, '')
      const data = readJson(join(dir, name)) || {}
      byDomain.set(domain, data)
    }
    // 先把所有已翻译条目按 key 汇总，忽略它当前落在哪个域
    const translated = new Map()
    for (const data of byDomain.values()) {
      for (const [key, value] of Object.entries(data)) {
        if (typeof value === 'string' && value) translated.set(key, value)
      }
    }
    // 人工覆写优先于机器译文
    const overrides = new Map()
    for (const [key, value] of Object.entries(overridesRaw)) {
      if (typeof value === 'string' && value && registry.has(key)) {
        overrides.set(key, value)
        translated.set(key, value)
      }
    }
    // 清理孤儿（源码里已经不存在的 key）
    const orphans = [...translated.keys()].filter(key => !registry.has(key))
    if (orphans.length && !checkOnly) {
      for (const key of orphans) {
        translated.delete(key)
        overrides.delete(key)
      }
    }
    // 重新按域落盘
    const nextByDomain = new Map()
    for (const key of translated.keys()) {
      const domain = assignment.get(key) || 'common'
      if (!nextByDomain.has(domain)) nextByDomain.set(domain, {})
      nextByDomain.get(domain)[key] = translated.get(key)
    }
    if (code === 'zh-CN') {
      // zh-CN 就是 key 本身，语言包只保留人工覆写文件
      nextByDomain.clear()
    } else if (withTraditional && code === 'zh-TW') {
      const { Converter } = await import('opencc-js')
      const convert = Converter({ from: 'cn', to: 'twp' })
      for (const key of registry.keys()) {
        if (translated.has(key)) continue
        translated.set(key, convert(key))
      }
      nextByDomain.clear()
      for (const [key, value] of translated) {
        const domain = assignment.get(key) || 'common'
        if (!nextByDomain.has(domain)) nextByDomain.set(domain, {})
        nextByDomain.get(domain)[key] = value
      }
    }

    if (!checkOnly) {
      // 删除不再需要的域文件（域拆分变化或条目被清空后留下的文件）
      const keep = new Set([...nextByDomain.keys()].map(domain => `${domain}.json`))
      for (const name of domainFiles) {
        if (name === 'overrides.json') continue
        if (!keep.has(name)) rmSync(join(dir, name), { force: true })
      }
      for (const [domain, data] of nextByDomain) {
        if (!Object.keys(data).length) {
          rmSync(join(dir, `${domain}.json`), { force: true })
          continue
        }
        writeJson(join(dir, `${domain}.json`), data)
      }
      // 人工覆写清单单独落盘（保持稳定顺序），导入机器译文时不会覆盖它
      if (overrides.size) {
        writeJson(join(dir, 'overrides.json'), Object.fromEntries(overrides))
      } else {
        rmSync(join(dir, 'overrides.json'), { force: true })
      }
      ensureLocaleEntry(dir)
    }

    const missing = code === 'zh-CN' ? [] : [...registry.keys()].filter(key => !translated.has(key))
    stats.push({
      code,
      translated: code === 'zh-CN' ? registry.size : translated.size,
      missing: missing.length,
      orphans: orphans.length,
    })
    if (orphans.length) problems.push(`${code}: 存在 ${orphans.length} 个源码里已不存在的孤儿条目`)
  }

  console.log(`[i18n-sync] 扫描 ${scannedFiles} 个文件，key ${registry.size} 个，调用点 ${occurrences} 处`)
  for (const item of stats) {
    const ratio = registry.size ? ((item.translated / registry.size) * 100).toFixed(1) : '0.0'
    console.log(`  ${item.code.padEnd(6)} 已翻译 ${String(item.translated).padStart(6)} / ${registry.size}  (${ratio}%)  缺失 ${item.missing}`)
  }
  if (problems.length) {
    console.log('[i18n-sync] 注意：')
    for (const problem of problems) console.log(`  - ${problem}`)
    if (checkOnly) process.exitCode = 1
  }
  console.log(`[i18n-sync] 清单：${relative(FRONTEND_ROOT, join(OUTPUT_DIR, 'keys.json'))}`)
}

/** 保证语言目录下有聚合入口 index.js（新增语言时自动补齐） */
function ensureLocaleEntry(dir) {
  const entry = join(dir, 'index.js')
  if (existsSync(entry)) return
  writeFileSync(entry, `/**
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
`, 'utf8')
}

await main()

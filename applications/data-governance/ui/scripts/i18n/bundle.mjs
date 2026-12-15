#!/usr/bin/env node
/**
 * 翻译包导出 / 导入（多语言持续迭代的关键工具）
 *
 * 导出：把某个语言尚未翻译的 key 按域切成若干批次，写到
 *       `output/i18n/bundles/<locale>/chunk-NNN.json`（纯 `{ "中文": "" }` 扁表），
 *       并生成 `index.json` 作为批次清单，供翻译（人工或 Agent）分批处理。
 * 导入：读取 `output/i18n/translations/<locale>/*.json`，做占位符与 key 合法性校验后
 *       写回 `src/i18n/locales/<locale>/<domain>.json`。
 *
 * 用法：
 *   node scripts/i18n/bundle.mjs export --locale en
 *   node scripts/i18n/bundle.mjs import --locale en
 *   node scripts/i18n/bundle.mjs status
 */
import { readFileSync, writeFileSync, readdirSync, mkdirSync, existsSync, rmSync } from 'node:fs'
import { dirname, join, relative, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'
import { extractPlaceholders } from './lib/scan.mjs'

const __dirname = dirname(fileURLToPath(import.meta.url))
const FRONTEND_ROOT = resolve(__dirname, '../..')
const LOCALES_ROOT = join(FRONTEND_ROOT, 'src', 'i18n', 'locales')
const OUTPUT_DIR = join(FRONTEND_ROOT, 'output', 'i18n')
const KEYS_FILE = join(OUTPUT_DIR, 'keys.json')

/** 每个批次最多多少个 key（太大模型输出易截断，太小则批次数过多） */
const CHUNK_SIZE = 220

const args = process.argv.slice(2)
const command = args[0]
const localeIndex = args.indexOf('--locale')
const locale = localeIndex >= 0 ? args[localeIndex + 1] : null

function readJson(filePath, fallback = null) {
  if (!existsSync(filePath)) return fallback
  return JSON.parse(readFileSync(filePath, 'utf8'))
}

function loadKeys() {
  const manifest = readJson(KEYS_FILE)
  if (!manifest) {
    console.error('[i18n-bundle] 缺少 output/i18n/keys.json，请先执行 npm run i18n:sync')
    process.exit(1)
  }
  return manifest
}

function loadTranslated(code) {
  const dir = join(LOCALES_ROOT, code)
  const translated = new Map()
  if (!existsSync(dir)) return translated
  for (const name of readdirSync(dir)) {
    if (!name.endsWith('.json')) continue
    const data = readJson(join(dir, name), {}) || {}
    for (const [key, value] of Object.entries(data)) {
      if (typeof value === 'string' && value) translated.set(key, value)
    }
  }
  return translated
}

function exportBundles(code) {
  const manifest = loadKeys()
  const translated = loadTranslated(code)
  const pending = Object.entries(manifest.keys)
    .filter(([key]) => !translated.has(key))
    .map(([key, meta]) => ({ key, ...meta }))

  const bundleDir = join(OUTPUT_DIR, 'bundles', code)
  rmSync(bundleDir, { recursive: true, force: true })
  mkdirSync(bundleDir, { recursive: true })

  // 按域分组后切批：同一批次的文案语境相近，术语更一致
  const byDomain = new Map()
  for (const item of pending) {
    if (!byDomain.has(item.domain)) byDomain.set(item.domain, [])
    byDomain.get(item.domain).push(item)
  }

  const index = []
  let chunkNumber = 0
  for (const [domain, items] of [...byDomain.entries()].sort((a, b) => a[0].localeCompare(b[0]))) {
    for (let offset = 0; offset < items.length; offset += CHUNK_SIZE) {
      const slice = items.slice(offset, offset + CHUNK_SIZE)
      const name = `chunk-${String(chunkNumber).padStart(3, '0')}.json`
      const payload = {}
      for (const item of slice) payload[item.key] = ''
      writeFileSync(join(bundleDir, name), `${JSON.stringify(payload, null, 2)}\n`, 'utf8')
      index.push({
        chunk: name,
        domain,
        count: slice.length,
        bundle: relative(FRONTEND_ROOT, join(bundleDir, name)).replace(/\\/g, '/'),
        output: `output/i18n/translations/${code}/${name}`,
      })
      chunkNumber += 1
    }
  }

  writeFileSync(join(bundleDir, 'index.json'), `${JSON.stringify({
    locale: code,
    generatedAt: new Date().toISOString(),
    totalKeys: Object.keys(manifest.keys).length,
    translated: translated.size,
    pending: pending.length,
    chunks: index,
  }, null, 2)}\n`, 'utf8')

  console.log(`[i18n-bundle] ${code}：待翻译 ${pending.length} 个 key，拆成 ${index.length} 个批次`)
  console.log(`[i18n-bundle] 批次目录：${relative(FRONTEND_ROOT, bundleDir)}`)
}

function importTranslations(code) {
  const manifest = loadKeys()
  const translationDir = join(OUTPUT_DIR, 'translations', code)
  if (!existsSync(translationDir)) {
    console.error(`[i18n-bundle] 没有找到译文目录：${relative(FRONTEND_ROOT, translationDir)}`)
    process.exit(1)
  }
  const valid = new Map()
  const problems = []
  // 只认当前批次清单里的文件：`translations/` 目录里往往会残留上一轮导出的旧分块，
  // 把旧分块也读进来会用过期译文覆盖新译文（并刷出成堆"key 不在源码中"的噪音）。
  const bundleIndex = readJson(join(OUTPUT_DIR, 'bundles', code, 'index.json'))
  const expectedChunks = bundleIndex && Array.isArray(bundleIndex.chunks)
    ? new Set(bundleIndex.chunks.map(chunk => chunk.chunk))
    : null
  const staleFiles = []
  for (const name of readdirSync(translationDir)) {
    if (!name.endsWith('.json')) continue
    if (expectedChunks && !expectedChunks.has(name)) {
      staleFiles.push(name)
      continue
    }
    let data
    try {
      data = JSON.parse(readFileSync(join(translationDir, name), 'utf8'))
    } catch (error) {
      problems.push(`${name}: JSON 解析失败 ${error.message}`)
      continue
    }
    for (const [key, value] of Object.entries(data)) {
      if (!manifest.keys[key]) {
        problems.push(`${name}: key 不在源码中：${key.slice(0, 40)}`)
        continue
      }
      if (typeof value !== 'string' || !value.trim()) continue
      // 只有调用点真的传了插值参数时，占位符才必须原样保留；
      // 否则 key 里的 `{xxx}` 只是文案本身（例如接口示例 JSON 的花括号）。
      if (manifest.keys[key].params !== false) {
        const expected = extractPlaceholders(key).slice().sort().join(',')
        const actual = extractPlaceholders(value).slice().sort().join(',')
        if (expected !== actual) {
          problems.push(`${name}: 占位符不匹配 [${key.slice(0, 30)}] 期望 {${expected}} 实际 {${actual}}`)
          continue
        }
      }
      valid.set(key, value.trim())
    }
  }

  // 保留已有译文（未被本批覆盖的）
  const existing = loadTranslated(code)
  for (const [key, value] of existing) {
    if (!valid.has(key)) valid.set(key, value)
  }

  // 人工审校覆写（<locale>/overrides.json）优先级最高：
  // 机器译文可以随时重跑，人工校准过的译法不该被下一轮导入冲掉。
  const overrides = readJson(join(LOCALES_ROOT, code, 'overrides.json')) || {}
  let overrideApplied = 0
  for (const [key, value] of Object.entries(overrides)) {
    if (!manifest.keys[key] || typeof value !== 'string' || !value.trim()) continue
    valid.set(key, value.trim())
    overrideApplied += 1
  }

  // 按 key 的归属域写回
  const byDomain = new Map()
  for (const [key, value] of valid) {
    const domain = manifest.keys[key]?.domain || 'common'
    if (!byDomain.has(domain)) byDomain.set(domain, {})
    byDomain.get(domain)[key] = value
  }
  const dir = join(LOCALES_ROOT, code)
  mkdirSync(dir, { recursive: true })
  for (const name of readdirSync(dir)) {
    if (name.endsWith('.json') && name !== 'overrides.json') rmSync(join(dir, name), { force: true })
  }
  for (const [domain, data] of byDomain) {
    const sorted = Object.fromEntries(Object.keys(data).sort((a, b) => a.localeCompare(b, 'zh-Hans-CN')).map(key => [key, data[key]]))
    writeFileSync(join(dir, `${domain}.json`), `${JSON.stringify(sorted, null, 2)}\n`, 'utf8')
  }

  const total = Object.keys(manifest.keys).length
  console.log(`[i18n-bundle] ${code}：导入译文 ${valid.size} / ${total}（${((valid.size / total) * 100).toFixed(1)}%）`)
  if (staleFiles.length) {
    console.log(`[i18n-bundle] 忽略 ${staleFiles.length} 个不属于当前批次的旧分块文件（可用 npm run i18n:bundle export 重新导出后清理）`)
  }
  if (overrideApplied) console.log(`[i18n-bundle] 应用人工覆写 ${overrideApplied} 条（${code}/overrides.json）`)
  if (problems.length) {
    console.log(`[i18n-bundle] 跳过 ${problems.length} 条异常：`)
    for (const problem of problems.slice(0, 20)) console.log(`  - ${problem}`)
  }
}

function printStatus() {
  const manifest = loadKeys()
  const total = Object.keys(manifest.keys).length
  console.log(`[i18n-bundle] 源码 key 总数：${total}`)
  for (const code of ['zh-CN', 'zh-TW', 'en', 'fr', 'ja', 'de']) {
    const translated = code === 'zh-CN' ? total : loadTranslated(code).size
    const bundleDir = join(OUTPUT_DIR, 'bundles', code)
    const index = readJson(join(bundleDir, 'index.json'))
    console.log(`  ${code.padEnd(6)} ${String(translated).padStart(6)} / ${total}  ${((translated / total) * 100).toFixed(1)}%  待翻批次 ${index ? index.chunks.length : '-'}`)
  }
}

if (command === 'export' && locale) exportBundles(locale)
else if (command === 'import' && locale) importTranslations(locale)
else if (command === 'status') printStatus()
else {
  console.log('用法：node scripts/i18n/bundle.mjs <export|import|status> [--locale en]')
  process.exit(1)
}

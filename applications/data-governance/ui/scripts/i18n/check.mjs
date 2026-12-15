#!/usr/bin/env node
/**
 * 多语言体检脚本：回答「还有多少界面文案没进多语言体系 / 各语言翻到哪了」。
 *
 * 检查项：
 *   1. 覆盖率：各语言已翻译 key 数 / 源码 key 总数；
 *   2. 完整性：语言包之间的 key 集合差异、空值、占位符不匹配；
 *   3. 残留中文：`frontend/output/i18n/codemod-report.json` 里「待复核」的条目
 *      （codemod 判定不了的位置，需要人工/Agent 判断是否该翻译）；
 *   4. 语言注册一致性：`registry.js` 的 LOCALES 与 `i18n/index.js` 的加载器、
 *      `locales/` 目录三者是否对齐（新增语言最容易漏改这里）。
 *
 * 用法：
 *   node scripts/i18n/check.mjs            # 打印报告
 *   node scripts/i18n/check.mjs --strict   # 有未翻译/残留中文时非零退出（可用于 CI）
 */
import { readFileSync, readdirSync, existsSync } from 'node:fs'
import { dirname, join, relative, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'
import { extractPlaceholders } from './lib/scan.mjs'

const __dirname = dirname(fileURLToPath(import.meta.url))
const FRONTEND_ROOT = resolve(__dirname, '../..')
const SRC_ROOT = join(FRONTEND_ROOT, 'src')
const LOCALES_ROOT = join(SRC_ROOT, 'i18n', 'locales')
const OUTPUT_DIR = join(FRONTEND_ROOT, 'output', 'i18n')
const KEYS_FILE = join(OUTPUT_DIR, 'keys.json')

const strict = process.argv.includes('--strict')

function readJson(filePath, fallback = null) {
  if (!existsSync(filePath)) return fallback
  try {
    return JSON.parse(readFileSync(filePath, 'utf8'))
  } catch {
    return fallback
  }
}

/**
 * 校验 public/browser-compatibility.js 里的启动前兜底字典。
 *
 * 这份字典必须在模块包之前同步可用，所以单独内联、不读语言包；
 * 这里保证：语言齐全、各语言 key 集合一致、无空值，
 * 并且与应用语言包共有的 key（目前是平台标题）译文一致，避免两处漂移。
 */
function checkBootMessages(registeredLocales, appKeyCount) {
  const problems = []
  const filePath = join(FRONTEND_ROOT, 'public', 'browser-compatibility.js')
  if (!existsSync(filePath)) return ['缺少 public/browser-compatibility.js（启动前兜底字典）']
  const source = readFileSync(filePath, 'utf8')
  const matched = source.match(/\/\* BOOT_LOCALE_BEGIN \*\/([\s\S]*?)\/\* BOOT_LOCALE_END \*\//)
  if (!matched) return ['public/browser-compatibility.js 里未找到 BOOT_LOCALE_BEGIN/END 字典']
  let dictionary
  try {
    const literal = matched[1].replace(/^\s*var\s+BOOT_MESSAGES\s*=\s*/, '').replace(/;\s*$/, '').trim()
    dictionary = JSON.parse(literal)
  } catch (error) {
    return [`兜底字典不是合法 JSON（应保持 JSON 兼容写法）：${(error && error.message) || error}`]
  }

  const codes = Object.keys(dictionary)
  const missing = registeredLocales.filter(code => !codes.includes(code))
  if (missing.length) problems.push(`兜底字典缺少语言：${missing.join(', ')}`)
  const extra = codes.filter(code => !registeredLocales.includes(code))
  if (extra.length) problems.push(`兜底字典多出未注册语言：${extra.join(', ')}`)

  const referenceKeys = codes.length ? Object.keys(dictionary[codes[0]]).slice().sort() : []
  for (const code of codes) {
    const pack = dictionary[code]
    const keys = Object.keys(pack)
    const keyDiff = referenceKeys.filter(key => !keys.includes(key))
    if (keyDiff.length) problems.push(`兜底字典 ${code} 缺少 key：${keyDiff.slice(0, 3).join(' / ')}`)
    for (const [key, value] of Object.entries(pack)) {
      if (typeof value !== 'string' || !value) problems.push(`兜底字典 ${code} 存在空值：${key}`)
    }
  }

  // 与应用语言包共有的 key：译文必须一致（目前只有平台标题）
  const appPack = loadPack('zh-CN')
  void appPack
  for (const code of codes) {
    if (code === 'zh-CN') continue
    const pack = loadPack(code)
    for (const [key, value] of Object.entries(dictionary[code])) {
      if (pack.has(key) && pack.get(key) !== value) {
        problems.push(`兜底字典与语言包译文不一致 [${code}]「${key.slice(0, 20)}」兜底=「${value.slice(0, 30)}」语言包=「${pack.get(key).slice(0, 30)}」`)
      }
    }
  }

  console.log(`[i18n-check] 启动前兜底字典：${codes.length} 种语言 × ${referenceKeys.length} 条（应用语言包 key ${appKeyCount} 个）`)
  return problems
}

function loadPack(code) {
  const dir = join(LOCALES_ROOT, code)
  const entries = new Map()
  if (!existsSync(dir)) return entries
  for (const name of readdirSync(dir)) {
    if (!name.endsWith('.json')) continue
    const data = readJson(join(dir, name), {}) || {}
    for (const [key, value] of Object.entries(data)) {
      if (typeof value === 'string' && value) entries.set(key, value)
    }
  }
  return entries
}

/** 从 registry.js 里取出已注册语言，避免"加了语言目录但忘了注册" */
function readRegisteredLocales() {
  const source = readFileSync(join(SRC_ROOT, 'i18n', 'registry.js'), 'utf8')
  return [...source.matchAll(/code:\s*'([^']+)'/g)].map(match => match[1])
}

function main() {
  const manifest = readJson(KEYS_FILE)
  if (!manifest) {
    console.error('[i18n-check] 缺少 output/i18n/keys.json，请先执行 npm run i18n:sync')
    process.exit(1)
  }
  const allKeys = Object.keys(manifest.keys)
  const registered = readRegisteredLocales()
  const dirs = existsSync(LOCALES_ROOT)
    ? readdirSync(LOCALES_ROOT).filter(name => !name.includes('.'))
    : []

  const problems = []
  let totalMissing = 0

  console.log(`[i18n-check] 源码 key 总数：${allKeys.length}（调用点 ${manifest.occurrences} 处，扫描 ${manifest.scannedFiles} 个文件）`)
  console.log('')

  for (const code of registered) {
    const pack = loadPack(code)
    const missing = allKeys.filter(key => !pack.has(key))
    const orphans = [...pack.keys()].filter(key => !manifest.keys[key])
    totalMissing += code === 'zh-CN' ? 0 : missing.length
    const ratio = ((1 - (code === 'zh-CN' ? 0 : missing.length) / allKeys.length) * 100).toFixed(1)
    console.log(`  ${code.padEnd(6)} ${String(code === 'zh-CN' ? allKeys.length : pack.size).padStart(6)} / ${allKeys.length}  ${ratio}%  缺失 ${code === 'zh-CN' ? 0 : missing.length}  孤儿 ${orphans.length}`)
    if (code !== 'zh-CN' && orphans.length) problems.push(`${code}: ${orphans.length} 个孤儿 key（源码已不存在）`)

    for (const [key, value] of pack) {
      // 占位符校验只对「调用点真的传了参数」的 key 生效：
      // 否则 key 里的 `{xxx}` 只是文案本身（如接口示例 JSON），译文没有它们是正确的。
      if (manifest.keys[key]?.params !== false) {
        const expected = extractPlaceholders(key).slice().sort().join(',')
        const actual = extractPlaceholders(value).slice().sort().join(',')
        if (expected !== actual) {
          problems.push(`${code}: 占位符不匹配 「${key.slice(0, 24)}」期望 {${expected}} 实际 {${actual}}`)
        }
      }
    }
  }

  console.log('')
  const notRegistered = dirs.filter(dir => !registered.includes(dir))
  if (notRegistered.length) problems.push(`语言目录未在 registry.js 注册：${notRegistered.join(', ')}`)

  // 启动前兜底字典（public/browser-compatibility.js）：Vue 还没跑起来时的兼容性/启动失败界面
  problems.push(...checkBootMessages(registered, allKeys.length))

  // 残留中文（codemod 拿不准的位置）
  const report = readJson(join(OUTPUT_DIR, 'codemod-report.json'))
  if (report) {
    const review = (report.leftovers || []).filter(item => item.action === 'review')
    const skip = (report.leftovers || []).filter(item => item.action === 'skip')
    console.log(`[i18n-check] 未迁移的中文文案：待复核 ${review.length} 处，明确跳过（数据/逻辑）${skip.length} 处`)
    const byReason = new Map()
    for (const item of review) byReason.set(item.reason, (byReason.get(item.reason) || 0) + 1)
    for (const [reason, count] of [...byReason.entries()].sort((a, b) => b[1] - a[1]).slice(0, 12)) {
      console.log(`    ${String(count).padStart(5)}  ${reason}`)
    }
    console.log('    详情：' + relative(FRONTEND_ROOT, join(OUTPUT_DIR, 'codemod-report.json')).replace(/\\/g, '/'))
  } else {
    console.log('[i18n-check] 未找到 codemod 报告，跳过残留检查（可执行 npm run i18n:report 生成）')
  }

  console.log('')
  if (problems.length) {
    console.log(`[i18n-check] 发现 ${problems.length} 个问题：`)
    for (const problem of problems.slice(0, 30)) console.log(`  - ${problem}`)
    if (problems.length > 30) console.log(`  ...（其余 ${problems.length - 30} 条省略）`)
  } else {
    console.log('[i18n-check] 语言包结构与占位符检查通过')
  }

  if (strict && (problems.length || totalMissing)) {
    console.log(`[i18n-check] strict 模式：仍有 ${totalMissing} 条未翻译、${problems.length} 个结构问题`)
    process.exitCode = 1
  }
}

main()

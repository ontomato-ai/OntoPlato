#!/usr/bin/env node
/**
 * 一次性修复：把「用了 i18nT 但没导入」的文件修好。
 *
 * 背景（2026-10）：codemod 第一版判断"文件里是否写过 @/i18n import"来决定要不要补 import，
 * 且把**自己注入的** `import { t } from '@/i18n'` 误判成"局部变量 t 重名"。
 * 于是二次运行时：文件改用 `i18nT(...)`，却因为"已经有 @/i18n import"而没补别名导入
 * → 运行时报 `i18nT is not defined`。
 *
 * 修复策略（幂等）：
 *   - 若文件 import 了 `{ t }` 且没有真正的局部 `t` 绑定 → 把 `i18nT(` 改回 `t(`；
 *   - 否则若没有导入 `i18nT` → 在最后一个 import 之后补 `import { t as i18nT } from '@/i18n'`。
 *
 * 用法：node scripts/i18n/repair-i18n-alias.mjs [--dry-run]
 */
import { readFileSync, writeFileSync, readdirSync, statSync, existsSync } from 'node:fs'
import { dirname, join, relative, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'
import { parse as parseSfc } from '@vue/compiler-sfc'
import { parse as parseJs } from '@babel/parser'
import { hasI18nBinding, hasLocalTBinding, SCRIPT_T, SCRIPT_T_ALIAS } from './lib/core.mjs'

const __dirname = dirname(fileURLToPath(import.meta.url))
const FRONTEND_ROOT = resolve(__dirname, '../..')
const SRC_ROOT = join(FRONTEND_ROOT, 'src')
const dryRun = process.argv.includes('--dry-run')

const EXCLUDE = [/^src[\\/]i18n[\\/]/]

function collectFiles(dir, out = []) {
  for (const entry of readdirSync(dir)) {
    const full = join(dir, entry)
    const info = statSync(full)
    if (info.isDirectory()) collectFiles(full, out)
    else if (/\.(vue|js|ts)$/.test(entry)) out.push(full)
  }
  return out
}

/** 取文件里所有脚本片段（.vue 取 script/scriptSetup，其余整文件） */
function scriptSegments(relPath, source) {
  if (!relPath.endsWith('.vue')) return [{ start: 0, code: source }]
  const { descriptor, errors } = parseSfc(source, { filename: relPath })
  if (errors && errors.length) return []
  return [descriptor.script, descriptor.scriptSetup]
    .filter(Boolean)
    .map(block => ({ start: block.loc.start.offset, code: block.content }))
}

function main() {
  const files = collectFiles(SRC_ROOT)
    .map(full => ({ full, rel: relative(FRONTEND_ROOT, full).replace(/\\/g, '/') }))
    .filter(item => !EXCLUDE.some(pattern => pattern.test(item.rel)))

  let touched = 0
  let reverted = 0
  let imported = 0

  for (const item of files) {
    const source = readFileSync(item.full, 'utf8')
    if (!source.includes(`${SCRIPT_T_ALIAS}(`)) continue
    const segments = scriptSegments(item.rel, source)
    if (!segments.length) continue
    const joined = segments.map(segment => segment.code).join('\n')

    if (hasI18nBinding(joined, SCRIPT_T_ALIAS)) continue

    let next = null
    const genuineConflict = hasLocalTBinding(joined)
    if (hasI18nBinding(joined, SCRIPT_T) && !genuineConflict) {
      // 已经导入了 t，而且没有真正重名 → 直接改回 t
      next = source.replace(new RegExp(`\\b${SCRIPT_T_ALIAS}\\(`, 'g'), `${SCRIPT_T}(`)
      reverted += 1
    } else {
      // 需要别名导入：插到最后一个 import 之后（找不到就插在文件首行之后）
      const target = segments[0]
      let anchor = target.start
      let parsed = null
      try {
        parsed = parseJs(target.code, {
          sourceType: 'unambiguous',
          plugins: ['typescript', 'jsx', 'decorators-legacy', 'classProperties', 'topLevelAwait'],
        })
      } catch {
        parsed = null
      }
      let lastImportEnd = null
      if (parsed) {
        for (const node of parsed.program.body) {
          if (node.type === 'ImportDeclaration') lastImportEnd = node.end
        }
      }
      const insertAt = lastImportEnd === null ? anchor : target.start + lastImportEnd
      const statement = `\nimport { ${SCRIPT_T} as ${SCRIPT_T_ALIAS} } from '@/i18n'`
      next = `${source.slice(0, insertAt)}${statement}${source.slice(insertAt)}`
      imported += 1
    }

    if (next !== null && next !== source) {
      touched += 1
      console.log(`[i18n-repair-alias] ${reverted && next.includes(`${SCRIPT_T}(`) ? '改回 t' : '补别名导入'} → ${item.rel}`)
      if (!dryRun) writeFileSync(item.full, next, 'utf8')
    }
  }

  console.log(`[i18n-repair-alias] ${dryRun ? '试运行' : '完成'}：处理 ${touched} 个文件（改回 t ${reverted} / 补导入 ${imported}）`)
  void existsSync
}

main()

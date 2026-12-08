#!/usr/bin/env node
/**
 * 导入完整性检查：调用了 t() / i18nT() 却忘了 import 的文件。
 *
 * 为什么单独一个脚本：多语言迁移把 `t()` 注入到几百个模块里，一旦漏了 import，
 * 构建**不会报错**（ESM 里是运行期 ReferenceError），要等用户点到那段代码才炸。
 * 本项目已经真出过一次（47 个文件 `i18nT is not defined`），所以把检查固化下来。
 *
 * 用法：node scripts/i18n/check-imports.mjs
 *   - 模板里的 `$t(...)` 走全局属性，不需要 import，不检查；
 *   - 带局部 `t` 参数的文件应当使用 `i18nT` 别名，同样要 import。
 */
import { readFileSync, readdirSync, statSync } from 'node:fs'
import { dirname, join, relative, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'
import { parse as parseSfc } from '@vue/compiler-sfc'
import { hasI18nBinding, hasLocalTBinding } from './lib/core.mjs'

const __dirname = dirname(fileURLToPath(import.meta.url))
const FRONTEND_ROOT = resolve(__dirname, '../..')
const SRC_ROOT = join(FRONTEND_ROOT, 'src')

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

/** 取文件的脚本片段（模板里的 $t 走全局属性，不参与检查） */
function scriptSegments(relPath, source) {
  if (!relPath.endsWith('.vue')) return [source]
  const { descriptor, errors } = parseSfc(source, { filename: relPath })
  if (errors && errors.length) return []
  return [descriptor.script, descriptor.scriptSetup].filter(Boolean).map(block => block.content)
}

function main() {
  const problems = []
  let scanned = 0
  for (const full of collectFiles(SRC_ROOT)) {
    const rel = relative(FRONTEND_ROOT, full).replace(/\\/g, '/')
    if (EXCLUDE.some(pattern => pattern.test(rel))) continue
    const source = readFileSync(full, 'utf8')
    const code = scriptSegments(rel, source).join('\n')
    if (!code) continue
    scanned += 1
    const callsPlain = /(?<![\w.$])t\s*\(/.test(code)
    const callsAlias = /(?<![\w.$])i18nT\s*\(/.test(code)
    if (callsAlias && !hasI18nBinding(code, 'i18nT')) {
      problems.push(`${rel} :: 用了 i18nT() 但没有 import { t as i18nT } from '@/i18n'`)
      continue
    }
    if (callsPlain && !hasI18nBinding(code, 't') && !hasI18nBinding(code, 'i18nT')) {
      // 局部 `t`（如箭头函数参数 t => t.id）不算漏 import
      if (!hasLocalTBinding(code)) {
        problems.push(`${rel} :: 用了 t() 但没有 import { t } from '@/i18n'`)
      }
    }
  }
  console.log(`[i18n-imports] 检查 ${scanned} 个脚本片段，问题 ${problems.length} 处`)
  for (const item of problems) console.log(`  - ${item}`)
  if (problems.length) process.exitCode = 1
}

main()

#!/usr/bin/env node
/**
 * 单文件语法校验器：确认 .vue / .js / .ts 改写后仍是合法语法。
 *
 * 用途：多语言改写（codemod 或人工/Agent 补翻）之后，快速确认没有把文件写坏，
 * 比跑整包构建快得多。
 *
 * 用法：
 *   node scripts/i18n/validate-files.mjs src/views/xxx.vue src/utils/yyy.js
 *   node scripts/i18n/validate-files.mjs --from-report output/i18n/codemod-report.json
 */
import { readFileSync, existsSync } from 'node:fs'
import { join, relative, resolve, dirname } from 'node:path'
import { fileURLToPath } from 'node:url'
import { parse as parseSfc } from '@vue/compiler-sfc'
import { parse as parseTemplate } from '@vue/compiler-dom'
import { parse as parseJs } from '@babel/parser'

const __dirname = dirname(fileURLToPath(import.meta.url))
const FRONTEND_ROOT = resolve(__dirname, '../..')

const JS_PLUGINS = ['typescript', 'jsx', 'decorators-legacy', 'classProperties', 'topLevelAwait']

function validate(relPath) {
  const full = join(FRONTEND_ROOT, relPath)
  if (!existsSync(full)) return `文件不存在：${relPath}`
  const source = readFileSync(full, 'utf8')
  try {
    if (relPath.endsWith('.vue')) {
      const { descriptor, errors } = parseSfc(source, { filename: relPath })
      if (errors && errors.length) return `SFC 解析失败：${errors[0].message || errors[0]}`
      if (descriptor.template) parseTemplate(descriptor.template.content, { comments: true })
      for (const block of [descriptor.script, descriptor.scriptSetup].filter(Boolean)) {
        parseJs(block.content, { sourceType: 'unambiguous', allowReturnOutsideFunction: true, plugins: JS_PLUGINS })
      }
      return null
    }
    parseJs(source, { sourceType: 'unambiguous', allowReturnOutsideFunction: true, plugins: JS_PLUGINS })
    return null
  } catch (error) {
    return (error && error.message) || String(error)
  }
}

const args = process.argv.slice(2)
let targets = args.filter(arg => !arg.startsWith('--'))
const reportIndex = args.indexOf('--from-report')
if (reportIndex >= 0) {
  const reportPath = join(FRONTEND_ROOT, args[reportIndex + 1])
  const report = JSON.parse(readFileSync(reportPath, 'utf8'))
  const files = new Set()
  for (const item of report.leftovers || []) if (item.filePath) files.add(item.filePath)
  targets = [...files]
}

if (!targets.length) {
  console.log('用法：node scripts/i18n/validate-files.mjs <相对 frontend 的文件路径...>')
  process.exit(1)
}

let failed = 0
for (const target of targets) {
  const problem = validate(target)
  if (problem) {
    failed += 1
    console.log(`FAIL ${target}\n     ${problem}`)
  }
}
console.log(`[i18n-validate] 校验 ${targets.length} 个文件，失败 ${failed} 个`)
if (failed) process.exitCode = 1
void relative

#!/usr/bin/env node
/**
 * 多语言迁移 codemod
 *
 * 用途：把 `frontend/src` 下界面里的简体中文文案改写成 `$t('中文')` / `t('中文')`，
 *      并输出 JSON 报告，列出「需要人工/Agent 复核」和「明确不改」的残留中文。
 *
 * 用法：
 *   node scripts/i18n/codemod.mjs --dry-run            # 只分析，不落盘
 *   node scripts/i18n/codemod.mjs                      # 应用改写
 *   node scripts/i18n/codemod.mjs --only src/views     # 只处理某个子路径
 *   node scripts/i18n/codemod.mjs --report out.json    # 自定义报告路径
 *
 * 口径见 docs/i18n/README.md；本脚本只处理「判定明确」的位置，
 * 拿不准的一律进报告交给复核，避免把数据/逻辑字符串翻掉。
 */
import { readFileSync, writeFileSync, mkdirSync, readdirSync, statSync } from 'node:fs'
import { dirname, join, relative, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'
import { parse as parseJs } from '@babel/parser'
import { parse as parseSfc } from '@vue/compiler-sfc'
import { parse as parseTemplate } from '@vue/compiler-dom'
import {
  EditCollector,
  SCRIPT_T,
  SCRIPT_T_ALIAS,
  analyzeJs,
  analyzeVueFile,
  hasI18nBinding,
  hasHan,
  hasLocalTBinding,
} from './lib/core.mjs'

const __dirname = dirname(fileURLToPath(import.meta.url))
const FRONTEND_ROOT = resolve(__dirname, '../..')
const SRC_ROOT = join(FRONTEND_ROOT, 'src')
const OUTPUT_DIR = join(FRONTEND_ROOT, 'output', 'i18n')

/** 不参与迁移的路径（内容数据、语言包自身、第三方产物） */
const EXCLUDE_PATTERNS = [
  /^src\/i18n\//,
  /^src\/content\//,
  /\/node_modules\//,
  /\/__tests__\//,
]

const args = process.argv.slice(2)
const dryRun = args.includes('--dry-run')
const onlyIndex = args.indexOf('--only')
const onlyFilter = onlyIndex >= 0 ? args[onlyIndex + 1] : null
const reportIndex = args.indexOf('--report')
const reportPath = reportIndex >= 0 ? args[reportIndex + 1] : join(OUTPUT_DIR, 'codemod-report.json')

function isExcluded(relPath) {
  const normalized = relPath.replace(/\\/g, '/')
  return EXCLUDE_PATTERNS.some(pattern => pattern.test(normalized))
}

function collectFiles(dir, out = []) {
  for (const entry of readdirSync(dir)) {
    const full = join(dir, entry)
    const info = statSync(full)
    if (info.isDirectory()) {
      collectFiles(full, out)
      continue
    }
    if (!/\.(vue|js|ts|jsx|tsx)$/.test(entry)) continue
    if (/\.d\.ts$/.test(entry)) continue
    out.push(full)
  }
  return out
}

/** 为普通 JS/TS 模块补 `import { t } from '@/i18n'`（已有同绑定则不重复加） */
function buildModuleImportEdit(source, edits) {
  const hasAlias = edits.some(edit => edit.text.includes(`${SCRIPT_T_ALIAS}(`))
  const binding = hasAlias ? SCRIPT_T_ALIAS : SCRIPT_T
  if (hasI18nBinding(source, binding)) return null
  let ast
  try {
    ast = parseJs(source, {
      sourceType: 'unambiguous',
      plugins: ['typescript', 'jsx', 'decorators-legacy', 'classProperties', 'topLevelAwait'],
    })
  } catch {
    return null
  }
  let anchor = 0
  for (const node of ast.program.body) {
    if (node.type === 'ImportDeclaration') anchor = node.end
  }
  if (anchor === 0) {
    const leading = ast.comments?.filter(comment => comment.start === 0)
    anchor = leading && leading.length ? leading[leading.length - 1].end : 0
  }
  const statement = binding === SCRIPT_T
    ? `import { ${SCRIPT_T} } from '@/i18n'`
    : `import { ${SCRIPT_T} as ${binding} } from '@/i18n'`
  const prefix = anchor === 0 ? '' : '\n'
  return { start: anchor, end: anchor, text: `${prefix}${statement}\n`, kind: 'js-import', key: '' }
}

function analyzeModuleFile({ filePath, source, onLeftover }) {
  const calleeName = hasLocalTBinding(source) ? SCRIPT_T_ALIAS : SCRIPT_T
  const result = analyzeJs({ code: source, offset: 0, calleeName, filePath, onLeftover })
  if (result.parseError) return { ...result, edits: [], parseError: result.parseError }
  const edits = [...result.edits]
  if (edits.length) {
    const importEdit = buildModuleImportEdit(source, edits)
    if (importEdit) edits.push(importEdit)
  }
  return { ...result, edits }
}

function applyEditsWithReport(source, edits) {
  const collector = new EditCollector(source)
  for (const edit of edits) collector.add(edit.start, edit.end, edit.text, edit.kind, edit.key)
  const applied = collector.apply()
  return { output: applied.output, edits: applied.edits, conflicts: applied.conflicts }
}

/**
 * 改写后重新解析一遍，确保产物仍是合法语法。
 * 任何解析失败都视为 codemod 缺陷，宁可跳过该文件也不能写坏源码。
 */
function validateOutput(relPath, output) {
  try {
    if (relPath.endsWith('.vue')) {
      const { descriptor, errors } = parseSfc(output, { filename: relPath })
      if (errors && errors.length) return `SFC 解析失败：${errors[0].message || errors[0]}`
      if (descriptor.template) {
        parseTemplate(descriptor.template.content, { comments: true })
      }
      for (const block of [descriptor.script, descriptor.scriptSetup].filter(Boolean)) {
        parseJs(block.content, {
          sourceType: 'unambiguous',
          allowReturnOutsideFunction: true,
          plugins: ['typescript', 'jsx', 'decorators-legacy', 'classProperties', 'topLevelAwait'],
        })
      }
      return null
    }
    parseJs(output, {
      sourceType: 'unambiguous',
      allowReturnOutsideFunction: true,
      plugins: ['typescript', 'jsx', 'decorators-legacy', 'classProperties', 'topLevelAwait'],
    })
    return null
  } catch (error) {
    return `改写后语法校验失败：${(error && error.message) || error}`
  }
}

function main() {
  const files = collectFiles(SRC_ROOT)
    .map(full => ({ full, rel: relative(FRONTEND_ROOT, full).replace(/\\/g, '/') }))
    .filter(item => !isExcluded(item.rel))
    .filter(item => !onlyFilter || item.rel.includes(onlyFilter.replace(/\\/g, '/')))

  const leftovers = []
  const changed = []
  const failed = []
  let keyCount = 0

  for (const item of files) {
    const source = readFileSync(item.full, 'utf8')
    if (!hasHan(source)) continue
    const onLeftover = info => leftovers.push(info)
    let result
    try {
      result = item.rel.endsWith('.vue')
        ? analyzeVueFile({ filePath: item.rel, source, onLeftover })
        : analyzeModuleFile({ filePath: item.rel, source, onLeftover })
    } catch (error) {
      failed.push({ file: item.rel, error: String((error && error.message) || error) })
      continue
    }
    if (result.parseError) {
      failed.push({ file: item.rel, error: String(result.parseError.message || result.parseError) })
      continue
    }
    if (!result.edits.length) continue
    const { output, edits, conflicts } = applyEditsWithReport(source, result.edits)
    if (conflicts.length) {
      failed.push({ file: item.rel, error: `编辑区间冲突 ${conflicts.length} 处` })
      continue
    }
    if (output === source) continue
    const validationError = validateOutput(item.rel, output)
    if (validationError) {
      failed.push({ file: item.rel, error: validationError })
      continue
    }
    keyCount += edits.filter(edit => edit.key).length
    changed.push({ file: item.rel, edits: edits.length })
    if (!dryRun) writeFileSync(item.full, output, 'utf8')
  }

  mkdirSync(OUTPUT_DIR, { recursive: true })
  writeFileSync(reportPath, JSON.stringify({
    generatedAt: new Date().toISOString(),
    dryRun,
    scannedFiles: files.length,
    changedFiles: changed.length,
    keyOccurrences: keyCount,
    changed,
    failed,
    leftovers,
  }, null, 2), 'utf8')

  const reviewCount = leftovers.filter(item => item.action === 'review').length
  const skipCount = leftovers.filter(item => item.action === 'skip').length
  console.log(`[i18n-codemod] ${dryRun ? '试运行' : '已改写'}：文件 ${changed.length} 个，文案点 ${keyCount} 处`)
  console.log(`[i18n-codemod] 残留：待复核 ${reviewCount} 处，明确跳过 ${skipCount} 处`)
  if (failed.length) console.log(`[i18n-codemod] 解析失败/冲突 ${failed.length} 个文件（见报告）`)
  console.log(`[i18n-codemod] 报告：${relative(FRONTEND_ROOT, reportPath)}`)
}

main()

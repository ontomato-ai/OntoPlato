/**
 * 扫描源码中已迁移的多语言 key（`t('…')` / `$t('…')` / `i18nT('…')`）。
 *
 * 这是语言包同步、覆盖率检查、翻译包导入导出的共同入口。
 * key 就是简体中文原文，占位符使用 `{0}` / `{name}` 形式。
 */
import { parse as parseSfc } from '@vue/compiler-sfc'
import { parse as parseTemplate } from '@vue/compiler-dom'
import { parse as parseJs } from '@babel/parser'

export const TRANSLATE_CALLEES = new Set(['t', '$t', 'i18nT'])

const JS_PLUGINS = [
  'typescript', 'jsx', 'decorators-legacy', 'classProperties',
  'classPrivateProperties', 'classPrivateMethods', 'topLevelAwait', 'importAttributes',
]

const PLACEHOLDER_PATTERN = /\{(\d+|[a-zA-Z_$][\w$]*)\}/g

/** 提取 key 中的占位符（`{0}` / `{name}`） */
export function extractPlaceholders(key) {
  const found = []
  for (const match of String(key).matchAll(PLACEHOLDER_PATTERN)) {
    if (!found.includes(match[1])) found.push(match[1])
  }
  return found
}

function walk(node, visit) {
  if (!node || typeof node !== 'object') return
  if (Array.isArray(node)) {
    node.forEach(child => walk(child, visit))
    return
  }
  if (typeof node.type !== 'string') return
  visit(node)
  for (const key of Object.keys(node)) {
    if (['loc', 'start', 'end', 'leadingComments', 'trailingComments', 'innerComments', 'comments', 'extra'].includes(key)) continue
    const value = node[key]
    if (value && typeof value === 'object') walk(value, visit)
  }
}

function calleeName(callee) {
  if (!callee) return null
  if (callee.type === 'Identifier') return callee.name
  return null
}

/** 从一段 JS 源码里收集 key */
export function scanJsKeys(code, lineOffset = 0) {
  const keys = []
  let ast
  try {
    ast = parseJs(code, {
      sourceType: 'unambiguous',
      allowReturnOutsideFunction: true,
      allowAwaitOutsideFunction: true,
      plugins: JS_PLUGINS,
    })
  } catch {
    return keys
  }
  walk(ast.program, (node) => {
    if (node.type !== 'CallExpression') return
    const name = calleeName(node.callee)
    if (!name || !TRANSLATE_CALLEES.has(name)) return
    const first = node.arguments?.[0]
    if (!first) return
    let value = null
    if (first.type === 'StringLiteral' || (first.type === 'Literal' && typeof first.value === 'string')) {
      value = first.value
    } else if (first.type === 'TemplateLiteral' && first.expressions.length === 0) {
      value = first.quasis[0]?.value?.cooked ?? first.quasis[0]?.value?.raw ?? null
    }
    if (!value) return
    // 是否真的传了插值参数：没传参数的 key 里的 `{xxx}` 只是文案里的字面花括号
    // （例如接口示例 JSON），不能当作必须保留的占位符来校验。
    keys.push({ key: value, line: (node.loc?.start?.line || 0) + lineOffset, hasParams: (node.arguments?.length || 0) > 1 })
  })
  return keys
}

/** 从 .vue / .js / .ts 文件里收集 key */
export function scanFileKeys(filePath, source) {
  const results = []
  if (!filePath.endsWith('.vue')) return scanJsKeys(source)

  const { descriptor, errors } = parseSfc(source, { filename: filePath })
  if (errors && errors.length) return results

  if (descriptor.template) {
    const content = descriptor.template.content
    const lineOffset = descriptor.template.loc.start.line - 1
    let ast = null
    try {
      ast = parseTemplate(content, { comments: false })
    } catch {
      ast = null
    }
    const visitExpressions = (node) => {
      if (!node || typeof node !== 'object') return
      if (node.type === 5 && node.content?.content) {
        results.push(...scanJsKeys(node.content.content, lineOffset + (node.content.loc?.start?.line || 1) - 1))
      }
      for (const prop of node.props || []) {
        if (prop.type === 7 && prop.exp?.content) {
          results.push(...scanJsKeys(prop.exp.content, lineOffset + (prop.exp.loc?.start?.line || 1) - 1))
        }
      }
      for (const child of node.children || []) visitExpressions(child)
    }
    if (ast) visitExpressions(ast)
  }

  for (const block of [descriptor.script, descriptor.scriptSetup].filter(Boolean)) {
    results.push(...scanJsKeys(block.content, block.loc.start.line - 1))
  }
  return results
}

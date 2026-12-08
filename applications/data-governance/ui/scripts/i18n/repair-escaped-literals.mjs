#!/usr/bin/env node
/**
 * 一次性修复：纠正 codemod 早期版本对模板字面量转义的处理。
 *
 * 背景（2026-10）：第一版 codemod 用 `quasis[i].value.raw` 拼 key，导致源码里
 * `\n`、`\\` 这类转义被原样保留成「反斜杠 + n」两个字符；界面会显示成 `\n`，
 * curl 示例里的续行反斜杠也会变成两个。核心库已改为使用 `cooked`，
 * 本脚本负责把已经写进源码的这批字面量就地纠正（幂等，可重复执行）。
 *
 * 用法：node scripts/i18n/repair-escaped-literals.mjs
 */
import { readFileSync, writeFileSync, existsSync } from 'node:fs'
import { join, resolve, dirname } from 'node:path'
import { fileURLToPath } from 'node:url'
import { escapeSingleQuoted, escapeTemplateString } from './lib/core.mjs'

const __dirname = dirname(fileURLToPath(import.meta.url))
const FRONTEND_ROOT = resolve(__dirname, '../..')
const KEYS_FILE = join(FRONTEND_ROOT, 'output', 'i18n', 'keys.json')

/** 按 JS 转义规则还原字符串（只处理常见转义，未知转义原样保留） */
function decodeEscapes(value) {
  return String(value).replace(/\\(\\|n|r|t|'|"|u[0-9a-fA-F]{4}|x[0-9a-fA-F]{2})/g, (match, code) => {
    switch (code[0]) {
      case '\\': return '\\'
      case 'n': return '\n'
      case 'r': return '\r'
      case 't': return '\t'
      case "'": return "'"
      case '"': return '"'
      case 'u': return String.fromCharCode(parseInt(code.slice(1), 16))
      case 'x': return String.fromCharCode(parseInt(code.slice(1), 16))
      default: return match
    }
  })
}

function main() {
  if (!existsSync(KEYS_FILE)) {
    console.error('[i18n-repair] 缺少 output/i18n/keys.json，请先执行 npm run i18n:sync')
    process.exit(1)
  }
  const manifest = JSON.parse(readFileSync(KEYS_FILE, 'utf8'))
  const wrongKeys = Object.keys(manifest.keys).filter(key => key.includes('\\'))
  if (!wrongKeys.length) {
    console.log('[i18n-repair] 没有需要纠正的字面量')
    return
  }

  const pairs = new Map()
  for (const key of wrongKeys) {
    const corrected = decodeEscapes(key)
    if (corrected === key) continue
    pairs.set(key, corrected)
  }

  const files = new Set()
  for (const key of pairs.keys()) {
    for (const file of manifest.keys[key].files || []) files.add(file)
  }

  let touchedFiles = 0
  let touchedLiterals = 0
  for (const rel of files) {
    const full = join(FRONTEND_ROOT, rel)
    if (!existsSync(full)) continue
    let source = readFileSync(full, 'utf8')
    let changed = false
    for (const [wrong, right] of pairs) {
      for (const escaper of [escapeSingleQuoted, escapeTemplateString]) {
        const from = `'${escaper(wrong)}'`
        const to = `'${escaper(right)}'`
        if (from === to) continue
        while (source.includes(from)) {
          source = source.replace(from, to)
          touchedLiterals += 1
          changed = true
        }
      }
    }
    if (changed) {
      writeFileSync(full, source, 'utf8')
      touchedFiles += 1
      console.log(`[i18n-repair] 已纠正 ${rel}`)
    }
  }
  console.log(`[i18n-repair] 完成：${touchedLiterals} 处字面量，${touchedFiles} 个文件`)
}

main()

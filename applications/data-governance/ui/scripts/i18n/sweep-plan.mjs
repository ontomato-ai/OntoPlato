#!/usr/bin/env node
/**
 * 生成「残留中文清扫计划」：把 codemod 拿不准的位置按文件/行段打包成若干工作单元。
 *
 * 用途：`npm run i18n:codemod` 只处理判定明确的位置，剩下进 `output/i18n/codemod-report.json`
 * 的 `review` 条目需要逐个判断（是展示文案就改成 `$t()`，是数据就保持原样）。
 * 本脚本把它们切成"一次能看完"的单元，交给人工或 Agent 分批处理，避免遗漏。
 *
 * 用法：node scripts/i18n/sweep-plan.mjs [--unit-size 18] [--max-files 6]
 * 输出：frontend/output/i18n/sweep-plan.json
 */
import { readFileSync, writeFileSync, mkdirSync, existsSync } from 'node:fs'
import { dirname, join, relative, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'

const __dirname = dirname(fileURLToPath(import.meta.url))
const FRONTEND_ROOT = resolve(__dirname, '../..')
const OUTPUT_DIR = join(FRONTEND_ROOT, 'output', 'i18n')
const REPORT_FILE = join(OUTPUT_DIR, 'codemod-report.json')

const args = process.argv.slice(2)
const unitSizeIndex = args.indexOf('--unit-size')
const UNIT_SIZE = unitSizeIndex >= 0 ? Number(args[unitSizeIndex + 1]) : 18
const maxFilesIndex = args.indexOf('--max-files')
const MAX_FILES = maxFilesIndex >= 0 ? Number(args[maxFilesIndex + 1]) : 6

if (!existsSync(REPORT_FILE)) {
  console.error('[i18n-sweep] 缺少 output/i18n/codemod-report.json，请先执行 npm run i18n:report')
  process.exit(1)
}

const report = JSON.parse(readFileSync(REPORT_FILE, 'utf8'))
const byFile = new Map()
for (const item of report.leftovers || []) {
  if (item.action !== 'review') continue
  if (!byFile.has(item.filePath)) byFile.set(item.filePath, [])
  byFile.get(item.filePath).push(item)
}

/** 给每个条目补上所在行的源码片段，方便判断是不是展示文案 */
for (const [file, entries] of byFile) {
  let lines = null
  try {
    lines = readFileSync(join(FRONTEND_ROOT, file), 'utf8').split(/\r?\n/)
  } catch {
    lines = null
  }
  for (const entry of entries) {
    const source = lines && entry.line > 0 ? lines[entry.line - 1] : ''
    entry.sourceLine = (source || '').trim().slice(0, 200)
  }
  entries.sort((a, b) => a.line - b.line)
}

const filesByCount = [...byFile.entries()].sort((a, b) => b[1].length - a[1].length)
const units = []
let current = []

function flush() {
  if (current.length) {
    const entries = current.flatMap(item => item.entries)
    units.push({ index: units.length, entries, fileCount: new Set(entries.map(item => item.filePath)).size })
    current = []
  }
}

for (const [file, entries] of filesByCount) {
  if (entries.length > UNIT_SIZE) {
    flush()
    for (let offset = 0; offset < entries.length; offset += UNIT_SIZE) {
      units.push({ index: units.length, entries: entries.slice(offset, offset + UNIT_SIZE), fileCount: 1 })
    }
    continue
  }
  const currentCount = current.reduce((sum, item) => sum + item.entries.length, 0)
  const distinctFiles = new Set(current.map(item => item.filePath)).size
  if (currentCount + entries.length > UNIT_SIZE || distinctFiles >= MAX_FILES) flush()
  current.push({ filePath: file, entries })
}
flush()

const total = units.reduce((sum, unit) => sum + unit.entries.length, 0)
mkdirSync(OUTPUT_DIR, { recursive: true })
writeFileSync(join(OUTPUT_DIR, 'sweep-plan.json'), `${JSON.stringify({
  generatedAt: new Date().toISOString(),
  totalEntries: total,
  unitCount: units.length,
  units,
}, null, 2)}\n`, 'utf8')

console.log(`[i18n-sweep] 待清扫 ${total} 处，切成 ${units.length} 个工作单元`)
console.log(`[i18n-sweep] 计划：${relative(FRONTEND_ROOT, join(OUTPUT_DIR, 'sweep-plan.json')).replace(/\\/g, '/')}`)

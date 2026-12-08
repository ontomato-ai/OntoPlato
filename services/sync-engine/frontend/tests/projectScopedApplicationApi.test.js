import test from 'node:test'
import assert from 'node:assert/strict'
import fs from 'node:fs'
import { fileURLToPath } from 'node:url'

const apiSource = fs.readFileSync(
  fileURLToPath(new URL('../src/api/index.js', import.meta.url)),
  'utf8',
)
const applicationStart = apiSource.indexOf('export const application = {')
const applicationEnd = apiSource.indexOf('// ========== Notifications API ==========', applicationStart)
assert.notEqual(applicationStart, -1, 'missing application API export')
assert.notEqual(applicationEnd, -1, 'missing application API boundary')
const applicationSource = apiSource.slice(applicationStart, applicationEnd)

function requestConfigFor(methodName) {
  const methodStart = applicationSource.indexOf(`${methodName}:`)
  assert.notEqual(methodStart, -1, `missing application API method ${methodName}`)
  const requestStart = applicationSource.indexOf('request({', methodStart)
  assert.notEqual(requestStart, -1, `missing request config for ${methodName}`)
  const requestEndCandidates = [
    applicationSource.indexOf('}),', requestStart),
    applicationSource.indexOf('})', requestStart),
  ].filter((index) => index >= 0)
  assert.ok(requestEndCandidates.length, `unterminated request config for ${methodName}`)
  const requestEnd = Math.min(...requestEndCandidates)
  return applicationSource.slice(requestStart + 'request({'.length, requestEnd)
}

function hasTopLevelProjectId(configSource) {
  let depth = 1
  let quote = null
  let escaped = false
  for (let index = 0; index < configSource.length; index += 1) {
    const character = configSource[index]
    if (quote) {
      if (escaped) escaped = false
      else if (character === '\\') escaped = true
      else if (character === quote) quote = null
      continue
    }
    if (character === "'" || character === '"' || character === '`') {
      quote = character
      continue
    }
    if (character === '{') {
      depth += 1
      continue
    }
    if (character === '}') {
      depth -= 1
      continue
    }
    if (depth !== 1 || !configSource.startsWith('projectId', index)) continue

    let previous = index - 1
    while (previous >= 0 && /\s/.test(configSource[previous])) previous -= 1
    if (previous >= 0 && configSource[previous] !== ',') continue
    const suffix = configSource.slice(index + 'projectId'.length)
    if (/^\s*(?::|,|$)/.test(suffix)) return true
  }
  return false
}

const projectAwareMethods = [...applicationSource.matchAll(/^\s*(\w+):\s*\(([^)]*)\)\s*=>/gm)]
  .filter(([, , parameters]) => parameters.split(',').map((value) => value.trim()).includes('projectId'))
  .map(([, methodName]) => methodName)

assert.ok(projectAwareMethods.length > 0, 'expected at least one project-aware application API method')

for (const methodName of projectAwareMethods) {
  test(`${methodName} binds projectId to the axios request config`, () => {
    assert.equal(hasTopLevelProjectId(requestConfigFor(methodName)), true)
  })
}

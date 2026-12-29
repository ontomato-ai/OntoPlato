import test from 'node:test'
import assert from 'node:assert/strict'
import { readFile } from 'node:fs/promises'
import { artifactLinkTarget, artifactPathFromHref, artifactPreviewFailure } from './artifact-links.mjs'

test('artifact paths follow the platform contract and preserve Chinese names', () => {
  assert.equal(artifactPathFromHref('outputs/数据源语义识别清单.md'), 'outputs/数据源语义识别清单.md')
  assert.equal(artifactPathFromHref('./outputs/a%20b.csv'), 'outputs/a b.csv')
  assert.equal(artifactPathFromHref('/outputs/数据源语义识别清单.md'), 'outputs/数据源语义识别清单.md')
  assert.equal(artifactPathFromHref('https://example.test/outputs/a.md'), null)
  assert.equal(artifactPathFromHref('outputs/../secret.txt'), null)
  assert.equal(artifactPathFromHref('/outputs/../secret.txt'), null)
  assert.equal(artifactPathFromHref('outputs//a.md'), null)
  assert.equal(artifactPathFromHref('outputs/./a.md'), null)
  assert.equal(artifactPathFromHref('outputs/'), null)
  assert.equal(artifactPathFromHref('notes.md'), null)
})

test('artifact targets bind only the referencing session and run', () => {
  const href = 'outputs/数据源语义识别清单.md'
  const first = artifactLinkTarget({href, sessionId:'session-A', runId:'run-A', title:'数据源语义识别清单.md'})
  const second = artifactLinkTarget({href, sessionId:'session-B', runId:'run-B', title:'数据源语义识别清单.md'})
  const third = artifactLinkTarget({href, sessionId:'session-C', runId:'run-C', title:'数据源语义识别清单.md'})
  assert.deepEqual(first.target, {sessionId:'session-A', runId:'run-A', path:href, title:'数据源语义识别清单.md'})
  assert.notDeepEqual(first.target, second.target)
  assert.equal(new Set([first.target.sessionId, second.target.sessionId, third.target.sessionId]).size, 3)
  assert.match(artifactLinkTarget({href, sessionId:'session-A', runId:''}).error, /无法确认/)
  assert.match(artifactLinkTarget({href, sessionId:'', runId:'run-A'}).error, /无法确认/)
  assert.equal(artifactLinkTarget({href:'/outputs/数据源语义识别清单.md', sessionId:'session-A', runId:'run-A'}).target.path, 'outputs/数据源语义识别清单.md')
  assert.match(artifactLinkTarget({href:'/outputs/../secret.md', sessionId:'session-A', runId:'run-A'}).error, /格式无效/)
  assert.equal(artifactLinkTarget({href:'https://example.test/a', sessionId:'session-A', runId:'run-A'}), null)
})

test('missing and unauthorized previews use fixed safe prompts', () => {
  assert.equal(artifactPreviewFailure('artifact_missing'), '该产物不存在或已失效，未跳转页面')
  assert.equal(artifactPreviewFailure('artifact_unavailable'), '当前账号无权查看该产物或产物暂不可用，未跳转页面')
  assert.doesNotMatch(artifactPreviewFailure('artifact_unavailable'), /http|outputs|stack|secret/i)
})

test('GeWu transform bridges to platform MarkdownView and AgentArtifactPreview without static navigation', async () => {
  const build = await readFile(new URL('../build.mjs', import.meta.url), 'utf8')
  assert.match(build, /provide\('gewu\.artifact\.open',openArtifactLink\)/)
  assert.match(build, /watch\(id,\(\)=>\{artifactPreviewTarget\.value=null/)
  assert.match(build, /artifactLinkTarget\(\{href,sessionId:id\.value,runId,title\}\)/)
  assert.match(build, /<component v-if="artifactPreviewTarget"/)
  assert.match(build, /handleArtifactPreviewLoaded/)
  assert.match(build, /MarkdownViewComponent/)
  assert.match(build, /handleArtifactLinkClick/)
  assert.match(build, /ai-markdown\.css/)
  assert.doesNotMatch(build, /window\.location|location\.href|window\.open/)
})

test('SDK boundary registers MarkdownView and AgentArtifactPreview for panel components', async () => {
  const base = await readFile(new URL('../../../../../packages/apps-sdk/src/base-components.ts', import.meta.url), 'utf8')
  const runtime = await readFile(new URL('../../../../../packages/panel-runtime/src/core/direct-run.ts', import.meta.url), 'utf8')
  assert.match(base, /MarkdownView:\s*\(\)\s*=>/)
  assert.match(base, /AgentArtifactPreview:\s*\(\)\s*=>/)
  assert.match(runtime, /installTemplateComponents\(app\)/)
})

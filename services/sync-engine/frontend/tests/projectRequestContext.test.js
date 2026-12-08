import test from 'node:test'
import assert from 'node:assert/strict'
import fs from 'node:fs'
import { fileURLToPath } from 'node:url'
import { AxiosHeaders } from 'axios'
import {
  applyProjectRequestContext,
  applyPluginRuntimeContextHeader,
  buildPluginRuntimeContextUrl,
  resolveRequestProjectId,
} from '../src/utils/projectRequestContext.js'

const requestSource = fs.readFileSync(
  fileURLToPath(new URL('../src/utils/request.ts', import.meta.url)),
  'utf8',
)

test('keeps data-sync project headers isolated for requests from two iframe tabs', () => {
  const firstRequest = { params: { project_id: 1 }, headers: {} }
  const secondRequest = { params: { project_id: 2 }, headers: {} }

  applyProjectRequestContext(firstRequest, { href: 'http://sync.local/?projectId=1' })
  applyProjectRequestContext(secondRequest, { href: 'http://sync.local/?projectId=2' })

  assert.equal(firstRequest.headers['X-Project-Id'], '1')
  assert.equal(secondRequest.headers['X-Project-Id'], '2')
})

test('uses one resolved project id for header and plugin runtime context URL', () => {
  const locationLike = {
    href: 'http://sync.local/?projectId=1&hostOrigin=http%3A%2F%2Fhost.local',
  }
  const config = { projectId: 2, params: { project_id: 2 }, headers: {} }

  const projectId = applyProjectRequestContext(config, locationLike)
  const runtimeContextUrl = buildPluginRuntimeContextUrl(projectId, locationLike)

  assert.equal(config.headers['X-Project-Id'], '2')
  assert.equal(
    runtimeContextUrl,
    'http://host.local/api/v1/plugins/runtime-context/remote.data_sync_service/projects/2',
  )
})

test('accepts FormData project context and rejects conflicting request context', () => {
  const data = new FormData()
  data.set('project_id', '5')

  assert.equal(resolveRequestProjectId({ data }), '5')
  assert.throws(
    () => resolveRequestProjectId({ projectId: 5, data: { project_id: 6 } }),
    /请求项目上下文不一致/,
  )
})

test('rejects conflicts within one data-sync request source and URL', () => {
  const formData = new FormData()
  formData.set('project_id', '1')
  formData.set('projectId', '2')

  for (const config of [
    { params: { project_id: 1, projectId: 2 } },
    { data: formData },
    { url: '/v1/projects/1?project_id=2' },
    { url: '/v1/items?project_id=1&project_id=2' },
  ]) {
    assert.throws(() => resolveRequestProjectId(config), /请求项目上下文不一致/)
  }
})

test('keeps the first resolved data-sync project id on retry', () => {
  const config = { params: { project_id: 7 }, headers: {} }
  applyProjectRequestContext(config, { href: 'http://sync.local/?projectId=7' })
  delete config.params

  assert.equal(applyProjectRequestContext(config, { href: 'http://sync.local/?projectId=8' }), '7')
  assert.equal(config.headers['X-Project-Id'], '7')
})

test('updates and removes plugin runtime headers case-insensitively', () => {
  const headers = new AxiosHeaders({
    'x-plugin-runtime-context-url': 'http://host/old/projects/1',
  })

  applyPluginRuntimeContextHeader(headers, 'http://host/new/projects/2')
  assert.equal(headers.get('X-Plugin-Runtime-Context-Url'), 'http://host/new/projects/2')
  assert.equal(Object.keys(headers.toJSON()).length, 1)

  applyPluginRuntimeContextHeader(headers, '')
  assert.equal(headers.has('X-Plugin-Runtime-Context-Url'), false)
})

test('data-sync axios interceptor does not read shared currentProjectId storage', () => {
  assert.match(requestSource, /applyProjectRequestContext\(config, window\.location\)/)
  assert.match(requestSource, /buildPluginRuntimeContextUrl\(projectId, window\.location\)/)
  assert.match(requestSource, /applyPluginRuntimeContextHeader\(config\.headers, contextUrl\)/)
  assert.doesNotMatch(requestSource, /localStorage\.getItem\(['"]currentProjectId['"]\)/)
})

test('data-sync 401 retry reuses the original axios config', () => {
  assert.match(requestSource, /return service\(error\.config\)/)
  assert.doesNotMatch(requestSource, /error\.config\.projectId\s*=\s*null/)
})

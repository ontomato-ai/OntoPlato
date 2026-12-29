import test from 'node:test'
import assert from 'node:assert/strict'
import { readFile } from 'node:fs/promises'
import { semanticPublishNotice } from '../src/views/v2/semanticPublishNotice.js'

test('native semantics publish uses positive success/info alerts instead of errors', () => {
  assert.deepEqual(semanticPublishNotice(2), {
    type: 'success',
    message: '已发布 2 项问数语义到 OntoPlato',
  })
  assert.deepEqual(semanticPublishNotice(0), {
    type: 'info',
    message: '当前项目没有已确认的业务术语或规则可发布',
  })
})

test('StartSyncV2 keeps publish notices outside the error/retry alert', async () => {
  const view = await readFile(new URL('../src/views/v2/StartSyncV2.vue', import.meta.url), 'utf8')
  assert.match(view, /semanticNotice\.value = semanticPublishNotice\(published\)/)
  assert.match(view, /:type="semanticNotice\.type"/)
  assert.doesNotMatch(view, /error\.value = published/)
})

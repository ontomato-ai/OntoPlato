import assert from 'node:assert/strict'
import test from 'node:test'

import {
  structureSkipDetail,
  structureSkipRecommendation,
  structureSkipTitle,
} from '../src/utils/syncIssueText.js'

test('结构跳过标题点出被拒绝的目标对象', () => {
  assert.equal(
    structureSkipTitle({ target: '/test092001/operation_log', statement: 'drop class if exists /test092001/operation_log' }),
    '目标端拒绝删除 /test092001/operation_log',
  )
})

test('结构跳过标题在没有 target 时退回语句原文', () => {
  assert.equal(structureSkipTitle({ statement: 'drop class if exists /ns/x' }), '目标端拒绝删除 drop class if exists /ns/x')
  assert.equal(structureSkipTitle({}), '目标端拒绝了本次结构删除')
})

test('结构跳过详情压平换行并截断超长原因', () => {
  const detail = structureSkipDetail({ reason: 'M3 MQL 执行失败:\n  /ns/x Has been refer by /ns/y,\n  can\'t drop .' })
  assert.equal(detail.includes('\n'), false)
  assert.match(detail, /Has been refer by/)

  const long = structureSkipDetail({ reason: 'x'.repeat(500) })
  assert.equal(long.length, 241) // 240 + 省略号
  assert.ok(long.endsWith('…'))
  assert.equal(structureSkipDetail({}), '目标端未返回拒绝原因。')
})

test('结构跳过建议指向目标端清理与命名空间重建', () => {
  const text = structureSkipRecommendation()
  assert.match(text, /目标端/)
  assert.match(text, /清空命名空间/)
})

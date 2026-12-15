import assert from 'node:assert/strict'
import test from 'node:test'

import {
  skippedDdlDetail,
  skippedDdlKindLabel,
  skippedDdlRecommendation,
  skippedDdlTarget,
  skippedDdlTitle,
} from '../src/utils/syncIssueText.js'

test('未执行的破坏性结构变更：改列类型点出表.列与前后类型', () => {
  const item = { kind: 'type_change', table: 'process_route', column: 'process_seq', from: 'bigint', to: 'double' }
  assert.equal(skippedDdlKindLabel(item), '改列类型')
  assert.equal(skippedDdlTarget(item), 'process_route.process_seq')
  assert.equal(skippedDdlTitle(item), '本次未执行：改列类型 process_route.process_seq')
  assert.match(skippedDdlDetail(item), /bigint/)
  assert.match(skippedDdlDetail(item), /double/)
  assert.match(skippedDdlRecommendation(item), /auto/)
})

test('未执行的破坏性结构变更：删列/删表可读，M3 形态（class+field）同样成立', () => {
  assert.equal(skippedDdlKindLabel({ kind: 'drop_column' }), '删除列')
  assert.equal(skippedDdlKindLabel({ kind: 'drop_table' }), '删除表')
  assert.equal(
    skippedDdlTitle({ kind: 'drop_column', table: 'equipment', column: 'legacy_col' }),
    '本次未执行：删除列 equipment.legacy_col',
  )
  assert.equal(
    skippedDdlTitle({ kind: 'drop_column', class: 'equipment', field: 'legacy_col' }),
    '本次未执行：删除列 equipment.legacy_col',
  )
  assert.equal(skippedDdlTitle({ kind: 'drop_table', table: 'process_route' }), '本次未执行：删除表 process_route')
})

test('未执行的破坏性结构变更：缺字段时退回语句原文，不抛异常', () => {
  assert.equal(skippedDdlKindLabel({}), '结构变更')
  assert.equal(skippedDdlTarget({}), '')
  assert.equal(skippedDdlTitle({}), '本次未执行：结构变更')
  assert.equal(
    skippedDdlTitle({ kind: 'drop_table', statement: 'DROP TABLE x' }),
    '本次未执行：删除表 DROP TABLE x',
  )
  assert.equal(skippedDdlDetail({ kind: 'drop_column', table: 't', column: 'c' }), '目标结构保持原样，本次没有执行这条变更。')
  assert.match(skippedDdlRecommendation({}), /DDL 策略/)
})

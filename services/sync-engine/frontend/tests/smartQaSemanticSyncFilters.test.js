import test from 'node:test'
import assert from 'node:assert/strict'

import {
  isPendingSemanticState,
  pendingSemanticCount,
} from '../src/views/application/smartQaSemanticSyncUtils.js'

test('pending semantic filter excludes consistent and remote-only records', () => {
  assert.equal(isPendingSemanticState('same'), false)
  assert.equal(isPendingSemanticState('remote_only'), false)
  assert.equal(isPendingSemanticState('local_only'), true)
  assert.equal(isPendingSemanticState('different'), true)
  assert.equal(isPendingSemanticState('remote_missing'), true)
  assert.equal(isPendingSemanticState('unbound_remote_match'), true)
  assert.equal(isPendingSemanticState('identity_conflict'), true)
  assert.equal(isPendingSemanticState('ambiguous_name'), true)
})

test('pending semantic count uses the same state contract as the filter', () => {
  const rows = [
    { visible_sync_state: 'same' },
    { visible_sync_state: 'remote_only' },
    { visible_sync_state: 'local_only' },
    { visible_sync_state: 'different' },
  ]

  assert.equal(pendingSemanticCount(rows), 2)
})

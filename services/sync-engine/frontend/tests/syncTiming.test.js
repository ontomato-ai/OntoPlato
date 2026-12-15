import assert from 'node:assert/strict'
import test from 'node:test'
import { estimateSyncRemaining, syncTiming } from '../src/utils/syncTiming.js'

test('elapsed time is independent of progress and freezes at actual completion', () => {
  const start = '2026-11-25T06:00:00Z'
  const now = Date.parse('2026-11-25T06:01:00Z')
  assert.equal(syncTiming({ status: 'running', started_at: start }, now).elapsed, 60)
  assert.equal(syncTiming({ status: 'completed', started_at: start, completed_at: '2026-11-25T06:00:30Z' }, now).total, 30)
  assert.equal(syncTiming({ status: 'running' }, now).elapsed, null)
  assert.equal(syncTiming({ status: 'running', started_at: '2026-11-25T06:02:00Z' }, now).elapsed, null)
  assert.equal(syncTiming({ status: 'completed', started_at: '2026-11-25 14:00:00', completed_at: '2026-11-25T06:00:30Z' }, now).total, 30)
})

test('ETA needs observed write rate, stable known total and a recent sample', () => {
  const a = { at: 1000, total: 1000, synced: 100 }
  const b = { at: 11000, total: 1000, synced: 200 }
  assert.equal(estimateSyncRemaining(a, b, 11000), 80)
  assert.equal(estimateSyncRemaining(a, { ...b, total: 1100 }, 11000), null)
  assert.equal(estimateSyncRemaining(a, b, 30000), null)
  assert.equal(estimateSyncRemaining(a, { ...b, synced: 100 }, 11000), null)
  assert.equal(estimateSyncRemaining(null, b, 11000), null)
})

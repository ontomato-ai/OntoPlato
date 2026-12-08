import test from 'node:test'
import assert from 'node:assert/strict'

import { formatAppDateTime, parseAppTimestamp } from '../src/utils/time.js'

test('data-sync time parser distinguishes UTC and legacy Beijing timestamps', () => {
  assert.equal(parseAppTimestamp('2026-07-24T02:30:00Z'), Date.parse('2026-07-24T02:30:00Z'))
  assert.equal(parseAppTimestamp('2026-07-24T10:30:00'), Date.parse('2026-07-24T10:30:00+08:00'))
  assert.match(formatAppDateTime('2026-07-24T02:30:00Z'), /10:30/)
})

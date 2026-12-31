import test from 'node:test'
import assert from 'node:assert/strict'
import {
  isDashedRelationship,
  isDeferredRelationship,
  isSemanticOnlyRelationship,
  relationshipRealization,
} from './workbenchRelationshipDiagnostics.js'

test('relationship line style distinguishes deferred and semantic-only from materialized relationships', () => {
  const object = realization => ({ relationship_definition: { version: 'object-relationship/v1', realization } })

  assert.equal(relationshipRealization(object('deferred')), 'deferred')
  assert.equal(relationshipRealization(object('materialize')), 'materialize')
  assert.equal(relationshipRealization(object('semantic_only')), 'semantic_only')
  assert.equal(isDeferredRelationship(object('deferred')), true)
  assert.equal(isDashedRelationship(object('deferred')), true)
  assert.equal(isDeferredRelationship(object('materialize')), false)
  assert.equal(isDashedRelationship(object('materialize')), false)
  assert.equal(isSemanticOnlyRelationship(object('semantic_only')), true)
  assert.equal(isDashedRelationship(object('semantic_only')), true)
})

test('legacy materialization modes keep the same deferred and semantic-only line semantics', () => {
  assert.equal(isDashedRelationship({ materialization_mode: 'deferred' }), true)
  assert.equal(isDashedRelationship({ materialization_mode: 'semantic_only' }), true)
  assert.equal(isDashedRelationship({ materialization_mode: 'source_backed' }), false)
  assert.equal(isDashedRelationship({}), false)
})
import test from 'node:test'
import assert from 'node:assert/strict'
import { countSelectedRelationshipDefinitions } from '../src/utils/syncSelectionSummary.js'

const relationship = (relationship_key, from_class, to_class) => ({ relationship_key, from_class, to_class })

function classesFor(names, relationships) {
  return names.map(class_name => {
    const relations = relationships.filter(item => item.from_class === class_name || item.to_class === class_name)
    return { class_name, relation_count: relations.length, relations }
  })
}

test('25 definitions including two self links are not the 48 card incidences', () => {
  const names = Array.from({ length: 16 }, (_, index) => `Class${index}`)
  const relationships = Array.from({ length: 23 }, (_, index) => relationship(`role_${index}`, names[index % 16], names[(index + 1) % 16]))
  relationships.push(relationship('org_parent', names[0], names[0]), relationship('asset_parent', names[1], names[1]))
  const classes = classesFor(names, relationships)
  assert.equal(classes.reduce((sum, item) => sum + item.relation_count, 0), 48)
  assert.equal(countSelectedRelationshipDefinitions(classes, names), 25)
})

test('partial selection follows either endpoint once and keeps distinct roles', () => {
  const classes = classesFor(['Order', 'Staff', 'Asset'], [
    relationship('requested_by', 'Order', 'Staff'),
    relationship('approved_by', 'Order', 'Staff'),
    relationship('asset_parent', 'Asset', 'Asset'),
  ])
  assert.equal(countSelectedRelationshipDefinitions(classes, ['Order']), 2)
  assert.equal(countSelectedRelationshipDefinitions(classes, ['Staff']), 2)
  assert.equal(countSelectedRelationshipDefinitions(classes, ['Order', 'Staff']), 2)
  assert.equal(countSelectedRelationshipDefinitions(classes, ['Asset']), 1)
  assert.equal(countSelectedRelationshipDefinitions(classes, ['Order', 'Asset']), 3)
})

test('empty selection and unrelated classes contribute no definitions', () => {
  const classes = classesFor(['Order', 'Empty'], [relationship('order_self', 'Order', 'Order')])
  assert.equal(countSelectedRelationshipDefinitions(classes, []), 0)
  assert.equal(countSelectedRelationshipDefinitions(classes, ['Empty']), 0)
  assert.equal(countSelectedRelationshipDefinitions(null, ['Order']), 0)
})

test('missing keys cannot be replaced by guesses from counts or endpoint pairs', () => {
  assert.equal(countSelectedRelationshipDefinitions([{ class_name: 'Order', relation_count: 5 }], ['Order']), null)
  assert.equal(countSelectedRelationshipDefinitions([{ class_name: 'Order', relations: [{ from_class: 'Order', to_class: 'Staff' }] }], ['Order']), null)
  assert.equal(countSelectedRelationshipDefinitions([{ class_name: 'Empty', relation_count: 0 }], ['Empty']), 0)
})

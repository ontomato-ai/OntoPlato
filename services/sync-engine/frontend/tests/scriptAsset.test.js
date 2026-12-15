import assert from 'node:assert/strict'
import test from 'node:test'
import { scriptAssetManifest } from '../src/utils/scriptAsset.js'

test('published execution package exposes editable source and frozen references', () => {
  const manifest = { source: 'print("example")', language: 'python', target_ids: [3],
    source_refs: ['ds-1-SALES_ORDER'], lineage_refs: ['class:sales_order'],
    timeout_seconds: 7200, retry_safe: true, version_group: 'orders', version_no: 2,
    entrypoint: 'Main', resource_budget: { memory_mb: 512 }, input_schema: { type: 'object' } }
  assert.equal(scriptAssetManifest({ payload: { manifest, artifacts: {}, checksum: 'x' } }), manifest)
})

test('building assets retain their raw manifest and new scripts start empty', () => {
  const manifest = { source: 'class Example {}', language: 'java', entrypoint: 'Example' }
  assert.equal(scriptAssetManifest({ payload: manifest }), manifest)
  assert.deepEqual(scriptAssetManifest(null), {})
})

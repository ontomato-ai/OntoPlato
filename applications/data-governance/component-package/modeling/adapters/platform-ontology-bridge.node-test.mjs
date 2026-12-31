import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { fileURLToPath } from 'node:url'
import { publishPlatformOntologyThroughBridge } from '../../shared/platform-ontology-publish.mjs'

const panelPath = fileURLToPath(new URL('../../../../../packages/builtin-panels/governance/datagov-workbench/panel.mjs', import.meta.url))

test('GEWU-R6.1 production modeling panel bridge forwards the selected ontology through the shared gate', async () => {
  const source = readFileSync(panelPath, 'utf8').replace(/^import .*$/gm, '')
  const AsyncFunction = Object.getPrototypeOf(async function () {}).constructor
  const calls = []
  let provided = null
  const hash = 'c'.repeat(64)
  const preview = {
    projectId: 7,
    ontologyId: 42,
    source: { version: 'v3.2', status: 'draft', updatedAt: '2026-12-24T10:00:00Z', namespace: 'document_ontology', digest: hash },
    sourceVersion: 'v3.2',
    namespace: 'document_ontology',
    draftDigest: hash,
    platform: { digest: hash, complete: true, versionAvailable: false, counts: { objects: 1, attributes: 1, relationships: 0, interfaceTypes: 0 } },
    platformDigest: hash,
    platformVersionAvailable: false,
    attribution: { status: 'verified', source: 'positive-publish-confirmation', recordCount: 1, definitionKeyCount: 2, conflictingKeys: [], unverifiedMatched: [], unsettled: null, digest: hash },
    diff: {
      objects: { added: [], modified: [], removed: [], unattributed: [] },
      attributes: { added: [{ className: 'Customer', name: 'tier' }], modified: [], removed: [], unattributed: [] },
      relationships: { added: [], modified: [], removed: [], unattributed: [] },
    },
    constraints: { status: 'unknown', platformComparable: false, draftCount: 0, message: '约束未比对。' },
    counts: { added: 1, modified: 0, removed: 0, unattributed: 0, constraintsUnknown: 0 },
    destructive: false,
    plan: { kind: 'create_attribute', operation: 'createAttribute', path: '/ontology/model/attribute/create', body: { className: 'Customer', name: 'tier' }, addedKeys: ['attribute:Customer.tier'], summary: '将追加属性。', basis: { version: 1, projectId: 7, ontologyId: 42, sourceVersion: 'v3.2', sourceDigest: hash, platformDigest: hash, attributionDigest: hash, changeSetDigest: hash, expectedPostPlatformDigest: hash, definitionKeys: ['attribute:Customer.tier'], basisDigest: hash } },
    capability: { available: true, code: null, required: null },
    blocker: null,
    blockers: [],
    summary: '新增属性。',
    limitations: [],
    unmanaged: { interfaceTypes: 0, workDraftMetadata: [] },
    basis: {
      version: 1, projectId: 7, ontologyId: 42,
      sourceVersion: 'v3.2', sourceDigest: hash, platformDigest: hash,
      attributionDigest: hash, changeSetDigest: hash, expectedPostPlatformDigest: hash,
      definitionKeys: ['attribute:Customer.tier'], basisDigest: hash,
    },
    zeroWrites: true,
  }
  const result = {
    status: 'executed', applied: true, operation: 'createAttribute', projectId: 7, ontologyId: 42, sourceVersion: 'v3.2',
    verification: { complete: true, platformReadback: true, sourceReadback: true, constraintsVerified: false, platformVersionVerified: false },
    message: '本次确认变更已写入并从平台同源回读一致。',
    constraints: { status: 'unknown', platformComparable: false, message: '约束未比对。' },
    limitations: [],
    attribution: { attributable: true, definitionKeys: ['attribute:Customer.tier'], basisDigest: hash },
  }
  const instance = {
    operationIdOf(slot, name) {
      calls.push(['operationIdOf', slot, name])
      return `${slot}.${name}`
    },
    async readOperation(operationId, payload) {
      calls.push(['readOperation', operationId, payload.input.args])
      return { kind: 'json', value: preview }
    },
    async writeOperation(operationId, payload) {
      calls.push(['writeOperation', operationId, payload.call.input.args])
      return {
        decision: 'confirm',
        response: { kind: 'dispatched', outcome: { kind: 'success', data: { result } } },
      }
    },
    async uploadFile() { return { uploadId: 'fixture' } },
  }
  await new AsyncFunction('mountPanel', 'usePanelContext', 'usePanelOperation', 'provide', 'shallowRef', source)(
    async config => { await config.setup() },
    () => ({ instance }),
    () => undefined,
    (name, value) => { if (name === 'gewu.modeling.ops.v1') provided = value },
    value => ({ value }),
  )
  assert.ok(provided, 'modeling panel must provide its operation bridge')
  const outcome = await publishPlatformOntologyThroughBridge(provided, { ontologyId: 42 })
  assert.equal(outcome.status, 'executed')
  assert.deepEqual(calls, [
    ['operationIdOf', 'publish', 'gewu_previewPlatformOntologyPublish'],
    ['readOperation', 'publish.gewu_previewPlatformOntologyPublish', [42]],
    ['operationIdOf', 'publish', 'gewu_publishPlatformOntology'],
    ['writeOperation', 'publish.gewu_publishPlatformOntology', [42]],
  ])

  calls.length = 0
  let generation = 1
  let resolveWrite
  let startedResolve
  const started = new Promise(resolve => { startedResolve = resolve })
  const pending = new Promise(resolve => { resolveWrite = resolve })
  instance.writeOperation = async (operationId, payload) => {
    calls.push(['writeOperation', operationId, payload.call.input.args])
    startedResolve()
    return pending
  }
  const switched = publishPlatformOntologyThroughBridge(provided, {
    ontologyId: 42, isCurrent: () => generation === 1,
  })
  await started
  generation = 2
  generation = 3
  resolveWrite({
    decision: 'confirm',
    response: { kind: 'dispatched', outcome: { kind: 'success', data: { result } } },
  })
  const failure = await switched.catch(error => error)
  assert.equal(failure.code, 'PLATFORM_ONTOLOGY_CONTEXT_CHANGED_AFTER_DISPATCH')
  assert.equal(failure.message.includes('未写入'), false)
  assert.equal(failure.details.dispatched, true)
  assert.equal(failure.details.ontologyId, 42)
  assert.equal(failure.details.result, result)
  assert.deepEqual(calls, [
    ['operationIdOf', 'publish', 'gewu_previewPlatformOntologyPublish'],
    ['readOperation', 'publish.gewu_previewPlatformOntologyPublish', [42]],
    ['operationIdOf', 'publish', 'gewu_publishPlatformOntology'],
    ['writeOperation', 'publish.gewu_publishPlatformOntology', [42]],
  ])

  calls.length = 0
  const resumeOptions = { action: 'resume', planId: hash }
  instance.writeOperation = async (operationId, payload) => {
    calls.push(['writeOperation', operationId, payload.call.input.args])
    return {
      decision: 'confirm',
      response: { kind: 'dispatched', outcome: { kind: 'success', data: { result } } },
    }
  }
  await provided.previewPlatformOntologyPublish(42, resumeOptions)
  await provided.publishPlatformOntology(42, resumeOptions)
  assert.deepEqual(calls, [
    ['operationIdOf', 'publish', 'gewu_previewPlatformOntologyPublish'],
    ['readOperation', 'publish.gewu_previewPlatformOntologyPublish', [42, resumeOptions]],
    ['operationIdOf', 'publish', 'gewu_publishPlatformOntology'],
    ['writeOperation', 'publish.gewu_publishPlatformOntology', [42, resumeOptions]],
  ])
})


test('GEWU-R7 publish version modal stays separate from OntoPlato platform publishing', () => {
  const build = readFileSync(new URL('../build.mjs', import.meta.url), 'utf8')
  const modal = readFileSync(new URL('../../../ui/src/views/project-workbench/WorkbenchFirstPublishModal.vue', import.meta.url), 'utf8')
  const view = readFileSync(new URL('../builtin/views/GewuReleasePublish.vue', import.meta.url), 'utf8')

  assert.doesNotMatch(build, /platformPublishModal|firstPublishModalPath|platformOntologyPublish|publishPlatformOntologyDefinition|publishPlatformOntologyThroughBridge/)
  assert.doesNotMatch(build, /发布本体到 OntoPlato（受控分步发布）|发布到 OntoPlato<\/a-button>/)
  assert.match(modal, /保存为待提交版本/)
  assert.match(modal, /确认并发布/)
  assert.doesNotMatch(modal, /发布到 OntoPlato|platformPublish|publish-platform|platform-publish/)
  assert.doesNotMatch(view, /platformOntologyPublish|publishPlatformOntologyDefinition|publish-platform|platform-publish/)
})

test('GEWU-R8 composer context resources use project search and expose only ontology objects', () => {
  const build = readFileSync(new URL('../build.mjs', import.meta.url), 'utf8')
  assert.match(build, /searchContextResources\(\{query:''\}\)/)
  assert.match(build, /localOntologyResources=computed\(\(\)=>resources\.value\.filter\(item=>item\.type==='ontology_object'\)/)
  assert.match(build, /!\[[^\]]*'ontology_attribute'[^\]]*'ontology_relationship'[^\]]*\]\.includes\(row\.type\)/)
  assert.match(build, /composerResources=computed\(\(\)=>\[\.\.\.mentionResources\.value,\.\.\.localOntologyResources\.value/)
  assert.doesNotMatch(build, /composerResources=computed\(\(\)=>\[\.\.\.resources\.value/)
})

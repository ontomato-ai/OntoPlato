// Production bridge used by the fused DataGov sync entrypoint. Each call names
// the selected ontology explicitly and reaches the shared named operations.
export function createSyncPlatformOntologyBridge(member, writeResultData) {
  return {
    async previewPlatformOntologyPublish(ontologyId, options) {
      const operationId = member.instance.operationIdOf(member.key, 'previewPlatformOntologyPublish')
      const args = options ? [ontologyId, options] : [ontologyId]
      const preview = await member.instance.readOperation(operationId, { input: { args } })
      if (!preview || preview.kind !== 'json') {
        throw Object.assign(new Error('未能核对平台本体发布差异'), { code: 'PLATFORM_ONTOLOGY_PUBLISH_EMPTY_RECEIPT' })
      }
      return preview.value
    },
    async publishPlatformOntology(ontologyId, options) {
      const operationId = member.instance.operationIdOf(member.key, 'publishPlatformOntology')
      const args = options ? [ontologyId, options] : [ontologyId]
      const result = await member.instance.writeOperation(operationId, {
        call: { target: null, input: { args } },
      })
      const payload = await writeResultData(result, '发布本体到 OntoPlato')
      return payload && typeof payload === 'object' && payload.result && typeof payload.result === 'object'
        ? payload.result : payload
    },
  }
}

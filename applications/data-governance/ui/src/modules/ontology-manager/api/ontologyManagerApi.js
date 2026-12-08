import { selectManagedOntology } from '../domain/ontologyManagerModel.js'
import { t } from '@/i18n'


function warningFor(key, error) {
  return {
    key,
    message: error?.response?.data?.detail || error?.message || t('{0}读取失败', [key]),
  }
}

async function optionalFact(key, load) {
  try {
    return { key, value: await load(), warning: null }
  } catch (error) {
    return { key, value: null, warning: warningFor(key, error) }
  }
}

function optionalCall(key, load) {
  return optionalFact(key, async () => {
    if (typeof load !== 'function') return null
    return load()
  })
}

function collectWarnings(...results) {
  return results.map(item => item.warning).filter(Boolean)
}

function unwrapManagerData(response) {
  let value = response
  for (let index = 0; index < 2; index += 1) {
    if (!value || typeof value !== 'object' || Array.isArray(value)
      || !Object.prototype.hasOwnProperty.call(value, 'data')) break
    value = value.data
  }
  return value ?? {}
}

function managerRows(response, keys = []) {
  const value = unwrapManagerData(response)
  if (Array.isArray(value)) return value
  if (!value || typeof value !== 'object') return []
  for (const key of keys) {
    if (Array.isArray(value[key])) return value[key]
  }
  return []
}

function publishedVersionRow(item = {}) {
  const releaseKind = String(item.release_kind || '').trim().toLowerCase()
  const snapshotType = String(item.snapshot_type || '').trim().toLowerCase()
  const status = String(item.status || '').trim().toLowerCase()
  return releaseKind === 'published'
    || (!releaseKind && snapshotType === 'published_release')
    || (!releaseKind && !snapshotType && status === 'published')
}

// The version-history API uses `version_id` for published releases while
// manager views historically consumed `id`. Normalize the public projection
// once so every consumer (service catalog, bindings, MCP) uses the same key.
function normalizePublishedVersion(item = {}) {
  const id = item.id ?? item.version_id ?? item.versionId ?? null
  return id === null || id === undefined ? null : { ...item, id }
}

export function publishedOntologyVersions(versions) {
  return managerRows(versions, ['versions', 'items'])
    .filter(publishedVersionRow)
    .map(normalizePublishedVersion)
    .filter(Boolean)
    .sort((left, right) => {
      const leftTime = Date.parse(left.published_at || left.created_at || '') || 0
      const rightTime = Date.parse(right.published_at || right.created_at || '') || 0
      return rightTime - leftTime || Number(right.id || 0) - Number(left.id || 0)
    })
}

export async function loadOntologyConsumerGovernance({
  apiClient,
  projectId,
  ontologyId,
  ontologyVersionId = null,
} = {}) {
  const ontologyApi = apiClient?.ontology
  if (!ontologyApi?.listManagerBindings
    || !ontologyApi?.listManagerBlueprints
    || !ontologyApi?.listManagerInvocations
    || !ontologyApi?.getManagerImpact) {
    throw new Error(t('本体管理模块缺少消费治理 API'))
  }

  const impactCall = () => (ontologyVersionId
    ? optionalCall(t('版本使用影响'), () => ontologyApi.getManagerImpact(
      projectId,
      ontologyId,
      { ontology_version_id: ontologyVersionId },
    ))
    : Promise.resolve({ key: t('版本使用影响'), value: null, warning: null }))

  const registryCall = () => (ontologyVersionId && typeof ontologyApi.getRegistry === 'function'
    ? optionalCall(t('已发布本体契约'), () => ontologyApi.getRegistry(
      projectId,
      ontologyId,
      { version_id: ontologyVersionId },
    ))
    : Promise.resolve({ key: t('已发布本体契约'), value: null, warning: null }))

  const [bindingsResult, impactResult, registryResult, blueprintsResult, invocationsResult] = await Promise.all([
    optionalCall(t('应用绑定'), () => ontologyApi.listManagerBindings(projectId, ontologyId)),
    impactCall(),
    registryCall(),
    optionalCall(t('应用蓝图'), () => ontologyApi.listManagerBlueprints(projectId, ontologyId)),
    optionalCall(t('调用审计'), () => ontologyApi.listManagerInvocations(projectId, ontologyId, {
      ...(ontologyVersionId ? { ontology_version_id: ontologyVersionId } : {}),
      limit: 100,
    })),
  ])

  return {
    bindings: managerRows(bindingsResult.value, ['bindings', 'items']),
    impact: impactResult.value === null || impactResult.value === undefined
      ? null
      : unwrapManagerData(impactResult.value),
    registry: registryResult.value === null || registryResult.value === undefined
      ? null
      : unwrapManagerData(registryResult.value),
    blueprints: managerRows(blueprintsResult.value, ['blueprints', 'items']),
    invocations: managerRows(invocationsResult.value, ['invocations', 'items']),
    warnings: collectWarnings(bindingsResult, impactResult, registryResult, blueprintsResult, invocationsResult),
  }
}

export async function loadOntologyManagerAssets({
  apiClient,
  projectId,
  selectedOntologyId = null,
} = {}) {
  if (!apiClient?.ontology?.listModels) {
    throw new Error(t('本体管理模块缺少平台 API 客户端'))
  }
  const [models, toolsResult, skillsResult] = await Promise.all([
    apiClient.ontology.listModels(projectId),
    optionalCall(t('工具目录'), () => apiClient.toolManagement?.list()),
    optionalCall(t('Skill 目录'), () => apiClient.skills?.list({ project_id: projectId })),
  ])
  const ontology = selectManagedOntology(models, selectedOntologyId)
  const base = {
    models,
    selectedOntologyId: ontology?.id ?? null,
    tools: toolsResult.value,
    skills: skillsResult.value,
    graph: null,
    mappingDefinitions: null,
    mappingBundles: null,
    revisions: null,
    releaseCandidates: null,
    versions: null,
    knowledgeReferences: null,
    warnings: collectWarnings(toolsResult, skillsResult),
  }
  if (!ontology?.id) return base

  const ontologyId = ontology.id
  const [graphResult, mappingDefinitionsResult, mappingBundlesResult, revisionsResult, releaseCandidatesResult, versionsResult, knowledgeReferencesResult] = await Promise.all([
    optionalCall(t('本体结构'), () => apiClient.ontology.getStructuredGraph(projectId, ontologyId)),
    optionalCall(t('映射规则'), () => apiClient.ontology.getMappingDefinitions(projectId, ontologyId)),
    optionalCall(t('映射规则版本'), () => apiClient.ontology.listMappingBundles(projectId, ontologyId)),
    optionalCall(t('本体版本'), () => apiClient.ontology.listRevisions(projectId, ontologyId, { include_snapshot: false })),
    optionalCall(t('待提交版本'), () => apiClient.ontology.listReleaseCandidates(projectId, ontologyId)),
    optionalCall(t('本体版本历史'), () => apiClient.ontology.getVersions(projectId, ontologyId, {
      include_checkpoints: true,
    })),
    optionalCall(t('知识依据'), () => apiClient.knowledge?.listOntologyReferences(projectId, ontologyId)),
  ])

  return {
    ...base,
    graph: graphResult.value,
    mappingDefinitions: mappingDefinitionsResult.value,
    mappingBundles: mappingBundlesResult.value,
    revisions: revisionsResult.value,
    releaseCandidates: releaseCandidatesResult.value,
    versions: versionsResult.value,
    knowledgeReferences: knowledgeReferencesResult.value,
    warnings: [
      ...base.warnings,
      ...collectWarnings(
        graphResult,
        mappingDefinitionsResult,
        mappingBundlesResult,
        revisionsResult,
        releaseCandidatesResult,
        versionsResult,
        knowledgeReferencesResult,
      ),
    ],
  }
}

export async function getOntologyRegistry({
  apiClient,
  projectId,
  ontologyId,
  versionId = null,
  version = null,
} = {}) {
  if (!apiClient?.ontology?.getRegistry) {
    throw new Error(t('本体管理模块缺少版本消费 API'))
  }
  const params = {}
  if (versionId) params.version_id = versionId
  if (version) params.version = version
  return apiClient.ontology.getRegistry(projectId, ontologyId, params)
}

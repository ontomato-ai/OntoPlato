/**
 * Ontology Store - 本体建模状态管理
 * 使用 Composition API 风格
 */
import { defineStore } from 'pinia'
import { ref, computed, shallowRef } from 'vue'
import api from '@/api'
import { createLatestRequestCoordinator } from '@/utils/trailingRefreshCoordinator.js'
import { normalizeOntologyDomain } from '@/utils/ontologyDomain.js'

function pickFirstNonEmpty(...values: any[]) {
  for (const value of values) {
    if (typeof value === 'string' && value.trim()) {
      return value.trim()
    }
  }
  return ''
}

function normalizeRelationAlias(...values: any[]) {
  const value = pickFirstNonEmpty(...values)
  if (!value) return ''
  if (value.length > 20) return ''
  if (/[。，；\n：:]/.test(value)) return ''
  return value
}

function toClassName(raw: string, fallback: string) {
  const value = raw || fallback
  const lastSegment = value.includes(':') ? value.split(':').pop() || value : value
  return lastSegment.replace(/[^a-zA-Z0-9_]/g, '_') || fallback
}

function normalizeAttribute(attribute: any, index: number) {
  const name = pickFirstNonEmpty(attribute?.name, attribute?.name_en, attribute?.attr_key, attribute?.alias, attribute?.property_name, attribute?.id, `attr_${index + 1}`)
  const attrKey = pickFirstNonEmpty(attribute?.attr_key, attribute?.attribute_key, name)
  return {
    ...attribute,
    property_id: pickFirstNonEmpty(attribute?.property_id, attribute?.id, name),
    attr_key: attrKey,
    attribute_key: pickFirstNonEmpty(attribute?.attribute_key, attrKey),
    name,
    alias: pickFirstNonEmpty(attribute?.alias, attribute?.name_zh, attribute?.label),
    type: pickFirstNonEmpty(attribute?.type, attribute?.data_type, 'string'),
    description: pickFirstNonEmpty(attribute?.description, attribute?.label),
    nullable: attribute?.nullable ?? true,
    required: attribute?.required ?? !(attribute?.nullable ?? true),
    constraint_spec: attribute?.constraint_spec && typeof attribute.constraint_spec === 'object'
      ? { ...attribute.constraint_spec }
      : {},
    generation_spec: attribute?.generation_spec && typeof attribute.generation_spec === 'object'
      ? { ...attribute.generation_spec }
      : {},
    is_primary_key: Boolean(attribute?.is_primary_key),
    is_foreign_key: Boolean(attribute?.is_foreign_key),
    source_field: pickFirstNonEmpty(attribute?.source_field),
    source_table: pickFirstNonEmpty(attribute?.source_table),
    lineage: attribute?.lineage || null,
    annotations: attribute?.annotations || {},
  }
}

function normalizeClass(cls: any, index: number) {
  const classAlias = pickFirstNonEmpty(cls?.class_alias, cls?.name_zh, cls?.label, cls?.name, cls?.table_name, `对象${index + 1}`)
  const className = pickFirstNonEmpty(cls?.class_name, cls?.name_en, cls?.entity_key, toClassName(cls?.id || cls?.name || classAlias, `Class_${index + 1}`))
  const rawAttributes = cls?.attributes || cls?.properties || []
  const domainId = pickFirstNonEmpty(
    cls?.domain,
    cls?.domain_key,
    cls?.domainKey,
    cls?.domain_id != null ? String(cls.domain_id) : '',
    cls?.domainId != null ? String(cls.domainId) : '',
    cls?.annotations?.domain
  )

  return {
    ...cls,
    class_id: pickFirstNonEmpty(cls?.class_id, cls?.id, className),
    class_name: className,
    class_alias: classAlias,
    entity_key: pickFirstNonEmpty(cls?.entity_key, className),
    name_zh: pickFirstNonEmpty(cls?.name_zh, classAlias),
    name_en: pickFirstNonEmpty(cls?.name_en, className),
    table_name: pickFirstNonEmpty(cls?.table_name, className),
    source_table: pickFirstNonEmpty(cls?.source_table, cls?.table_name, cls?.sourceTable),
    sourceTable: pickFirstNonEmpty(cls?.sourceTable, cls?.source_table, cls?.table_name),
    source_tables: cls?.source_tables || cls?.sourceTables || [],
    source_fields: cls?.source_fields || cls?.sourceFields || [],
    lineage: cls?.lineage || null,
    source_doc: pickFirstNonEmpty(cls?.source_doc, cls?.sourceDoc),
    sourceDoc: pickFirstNonEmpty(cls?.sourceDoc, cls?.source_doc),
    description: pickFirstNonEmpty(cls?.description),
    domain: domainId,
    domain_id: cls?.domain_id ?? cls?.domainId ?? null,
    domain_key: pickFirstNonEmpty(cls?.domain_key, cls?.domainKey, cls?.domain),
    domain_name: pickFirstNonEmpty(cls?.domain_name, cls?.domainName),
    semanticLayer: pickFirstNonEmpty(cls?.semanticLayer, cls?.semantic_layer),
    attributes: rawAttributes.map((attribute: any, attrIndex: number) => normalizeAttribute(attribute, attrIndex)),
    properties: rawAttributes.map((attribute: any, attrIndex: number) => normalizeAttribute(attribute, attrIndex)),
    primary_key: cls?.primary_key || null,
    annotations: cls?.annotations || {},
  }
}

function normalizeRelationship(rel: any, index: number, classNameMap: Map<string, string>) {
  const fromRaw = pickFirstNonEmpty(rel?.from_class, rel?.source_class, rel?.subject_class, rel?.source, rel?.from)
  const toRaw = pickFirstNonEmpty(rel?.to_class, rel?.target_class, rel?.object_class, rel?.target, rel?.to)
  const relationName = pickFirstNonEmpty(rel?.edge_name, rel?.name, rel?.label, rel?.id, `relation_${index + 1}`)
  const relationAlias = normalizeRelationAlias(rel?.edge_alias, rel?.relation_alias, rel?.showName, rel?.display_name, rel?.label)
  const fromClass = classNameMap.get(fromRaw) || toClassName(fromRaw, fromRaw || `Class_${index + 1}`)
  const toClass = classNameMap.get(toRaw) || toClassName(toRaw, toRaw || `Class_${index + 1}`)

  return {
    ...rel,
    id: pickFirstNonEmpty(rel?.id, rel?.relation_id, relationName),
    relation_id: pickFirstNonEmpty(rel?.relation_id, rel?.id, relationName),
    relationship_definition: rel?.relationship_definition || rel?.relationshipDefinition || {},
    edge_name: relationName,
    edge_alias: relationAlias,
    name: relationName,
    from_class: fromClass,
    to_class: toClass,
    type: pickFirstNonEmpty(rel?.type, 'association'),
    description: pickFirstNonEmpty(rel?.description, rel?.label),
    source_table: pickFirstNonEmpty(rel?.source_table),
    source_fields: rel?.source_fields || [],
    lineage: rel?.lineage || null,
    domain: pickFirstNonEmpty(rel?.domain, fromClass),
    range: pickFirstNonEmpty(rel?.range, toClass),
    cardinality: pickFirstNonEmpty(rel?.cardinality, '1:N'),
    inverse: pickFirstNonEmpty(rel?.inverse),
    annotations: rel?.annotations || {},
  }
}

function normalizeModelJson(modelJson: any = {}) {
  const graph = modelJson?.['@graph'] || {}
  const rawClasses = modelJson?.classes || graph?.classes || []
  const rawRelationships = modelJson?.relationships || graph?.relationships || []
  const classes = rawClasses.map((cls: any, index: number) => normalizeClass(cls, index))
  const classNameMap = new Map<string, string>()

  rawClasses.forEach((cls: any, index: number) => {
    const normalized = classes[index]
    const keys = [
      cls?.class_name,
      cls?.id,
      cls?.name,
      cls?.label,
      normalized.class_name,
    ].filter(Boolean)
    keys.forEach((key) => classNameMap.set(String(key), normalized.class_name))
  })

  const relationships = rawRelationships.map((rel: any, index: number) => normalizeRelationship(rel, index, classNameMap))

  return {
    ...modelJson,
    classes,
    relationships,
    layout: modelJson?.layout || null,
    domains: (modelJson?.domains || []).map((domain: any) => normalizeOntologyDomain(domain)),
    metadata: modelJson?.metadata || {},
  }
}

function normalizeReleasePackage(releasePackage: any = null) {
  if (!releasePackage) return null
  const artifacts = Array.isArray(releasePackage?.artifacts) ? releasePackage.artifacts : []
  const artifactMap = Object.fromEntries(
    artifacts
      .filter((item: any) => item?.artifact_type && item?.artifact_uri)
      .map((item: any) => [item.artifact_type, item.artifact_uri])
  )
  return {
    ...releasePackage,
    artifacts,
    formal_outputs: artifactMap,
  }
}

function normalizeOntologyModel(model: any) {
  if (!model) return model
  const graph = model.graph || {}
  const normalizedReleasePackage = normalizeReleasePackage(graph?.metadata?.release_package)
  return {
    ...model,
    graph: {
      ...normalizeModelJson(graph || {}),
      metadata: {
        ...(graph?.metadata || {}),
        release_package: normalizedReleasePackage,
        formal_outputs: normalizedReleasePackage?.formal_outputs || graph?.metadata?.formal_outputs || {},
      }
    },
    industry_template_id: model?.industry_template_id || graph?.metadata?.industry_template_id || null,
    industry_template_name: model?.industry_template_name || graph?.metadata?.industry_template_name || '',
  }
}

interface OntologyClass {
  class_id: string
  class_name: string
  table_name: string
  description: string
  properties: OntologyProperty[]
  primary_key: string | null
  annotations: Record<string, string>
}

interface OntologyProperty {
  property_id: string
  name: string
  type: string
  description: string
  nullable: boolean
  is_primary_key: boolean
  is_foreign_key: boolean
  annotations: Record<string, string>
}

interface OntologyRelation {
  relation_id: string
  name: string
  from_class: string
  to_class: string
  type: string
  description: string
  domain: string
  range: string
  cardinality: string
  inverse: string
  annotations: Record<string, string>
}

interface OntologyModel {
  id: number
  project_id: number
  namespace: string
  version: string
  status: 'draft' | 'published' | 'archived'
  confidence?: number
  created_at: string
  updated_at: string
  graph: {
    classes?: OntologyClass[]
    relationships?: OntologyRelation[]
    domains?: OntologyDomain[]
    layout?: {
      nodes?: Record<string, { x: number; y: number }>
      viewport?: Record<string, number>
    } | null
    metadata?: {
      source_tables?: number
      source_datasources?: number[]
      generated_by?: string
      version?: string
      llm_quality_score?: number
      description?: string
    }
  }
  quality_score?: number
  quality_level?: 'excellent' | 'good' | 'acceptable' | 'poor'
  passed_principles?: string[]
  failed_principles?: PrincipleCheck[]
}

interface OntologyDomain {
  name: string
  color?: string
}

interface PrincipleCheck {
  id: string
  name: string
  description: string
  issues: string[]
}

interface ModelingTask {
  task_id: string
  status: 'pending' | 'running' | 'completed' | 'failed' | 'cancelled'
  progress: number
  quality_score?: number
  quality_level?: string
  iterations?: number
  passed_principles?: string[]
  failed_principles?: PrincipleCheck[]
  checkpoints?: ModelingCheckpoint[]
  current_step?: string
  result?: { ontology_id?: number }
  error?: string
  created_at: string
  completed_at?: string
}

interface ModelingCheckpoint {
  iteration: number
  quality_score: number
  timestamp: string
}

interface ValidationResult {
  is_valid: boolean
  quality_score: number
  quality_level: string
  passed_principles: string[]
  failed_principles: PrincipleCheck[]
  warnings: string[]
  suggestions: string[]
}

export const useOntologyStore = defineStore('ontology', () => {
  // State
  const models = ref<OntologyModel[]>([])
  // 2026-10-15（性能，CDP 采样）：这里原来是深度 `ref` —— 整个本体模型（502：82 对象 / 6934 属性）被深层代理，
// 渲染时每次嵌套读取都过 Proxy（采样里 `get` 15.2s + `ct` 13.9s）。模型只在加载/刷新时**整体替换**，
// 不依赖嵌套字段的就地修改 ⇒ 用 `shallowRef`，去掉深层代理。
const currentModel = shallowRef<OntologyModel | null>(null)
  const currentTask = ref<ModelingTask | null>(null)
  const validationResult = ref<ValidationResult | null>(null)
  const loading = ref(false)
  const error = ref<string | null>(null)
  const currentReleasePackage = ref<any | null>(null)
  const modelsRequestCoordinator = createLatestRequestCoordinator()
  const modelRequestCoordinator = createLatestRequestCoordinator()

  // Getters
  const classes = computed(() => {
    if (!currentModel.value?.graph?.classes) {
      return []
    }
    return currentModel.value.graph.classes
  })

  const relations = computed(() => {
    if (!currentModel.value?.graph?.relationships) {
      return []
    }
    return currentModel.value.graph.relationships
  })

  const qualityLevel = computed(() => {
    if (!currentModel.value) return 'poor'
    return currentModel.value.quality_level
  })

  const qualityScore = computed(() => {
    if (!currentModel.value) return 0
    return currentModel.value.quality_score
  })

  const passedPrinciples = computed(() => {
    if (!currentModel.value) return 0
    return currentModel.value.passed_principles.length
  })

  const failedPrinciples = computed(() => {
    if (!currentModel.value) return []
    return currentModel.value.failed_principles
  })

  // Actions
  function fetchModels(projectId: string) {
    const requestKey = `project:${projectId}`
    return modelsRequestCoordinator.run(requestKey, async (lifecycle) => {
      loading.value = true
      error.value = null

      try {
        const response = await api.ontology.listModels(projectId)
        const nextModels = Array.isArray(response) ? response.map(normalizeOntologyModel) : []
        if (lifecycle.isCurrent()) {
          models.value = nextModels
          if (!nextModels.length) {
            currentModel.value = null
            currentReleasePackage.value = null
          }
        }
        return nextModels
      } catch (err: any) {
        if (lifecycle.isCurrent()) error.value = err.message
        console.error('Failed to fetch ontology models:', err)
        throw err
      } finally {
        if (lifecycle.isCurrent()) loading.value = false
      }
    })
  }

  function fetchModel(projectId: string, modelId: string) {
    const requestKey = `project:${projectId}:model:${modelId}`
    return modelRequestCoordinator.run(requestKey, async (lifecycle) => {
      loading.value = true
      error.value = null

      try {
        const response = await api.ontology.getModel(projectId, modelId)
        // `getModel` 已返回结构化快照（model_json）；不要再串行请求另一个完整快照。
        // 仅兼容极旧的、只返回模型元数据的后端响应时才回退到 structured/graph。
        let graph = response?.model_json || response?.data?.model_json || null
        if (!graph) {
          const graphResponse = await api.ontology.getStructuredGraph(projectId, modelId)
          graph = graphResponse?.data || graphResponse || {}
        }
        const nextModel = normalizeOntologyModel({ ...response, graph })
        let nextReleasePackage = nextModel?.graph?.metadata?.release_package || null
        if (!nextReleasePackage && nextModel?.status === 'published') {
          try {
            const releaseResponse = await api.ontology.getReleasePackage(projectId, modelId)
            nextReleasePackage = normalizeReleasePackage(releaseResponse?.data || releaseResponse || null)
            nextModel.graph.metadata = {
              ...(nextModel.graph?.metadata || {}),
              release_package: nextReleasePackage,
              formal_outputs: nextReleasePackage?.formal_outputs || {},
            }
          } catch (_err: any) {
            nextReleasePackage = nextModel?.graph?.metadata?.release_package || null
          }
        }
        if (lifecycle.isCurrent()) {
          currentModel.value = nextModel
          currentReleasePackage.value = nextReleasePackage
        }
        return nextModel
      } catch (err: any) {
        if (lifecycle.isCurrent()) error.value = err.message
        console.error('Failed to fetch ontology model:', err)
        throw err
      } finally {
        if (lifecycle.isCurrent()) loading.value = false
      }
    })
  }

  async function validateModel(modelId: string) {
    loading.value = true
    error.value = null

    try {
      const response = await api.ontology.validateModel?.(modelId)
      validationResult.value = response?.data || response || null
      return validationResult.value
    } catch (err: any) {
      error.value = err.message
      console.error('Failed to validate model:', err)
      throw err
    } finally {
      loading.value = false
    }
  }

  async function updateModel(projectId: string, modelId: string, data: Partial<OntologyModel>) {
    loading.value = true
    error.value = null

    try {
      const response = await api.ontology.updateModel(projectId, modelId, data)
      let graph = response?.model_json || response?.data?.model_json || null
      if (!graph) {
        const graphResponse = await api.ontology.getStructuredGraph(projectId, modelId)
        graph = graphResponse?.data || graphResponse || {}
      }
      currentModel.value = normalizeOntologyModel({ ...response, graph })

      const index = models.value.findIndex(m => Number(m.id) === Number(modelId))
      if (index !== -1) {
        models.value[index] = currentModel.value
      }

      return currentModel.value
    } catch (err: any) {
      error.value = err.message
      console.error('Failed to update model:', err)
      throw err
    } finally {
      loading.value = false
    }
  }

  async function deleteModel(projectId: string, modelId: string) {
    loading.value = true
    error.value = null

    try {
      await api.ontology.deleteModel(projectId, modelId)

      const index = models.value.findIndex(m => Number(m.id) === Number(modelId))
      if (index !== -1) {
        models.value.splice(index, 1)
      }

      if (Number(currentModel.value?.id) === Number(modelId)) {
        currentModel.value = null
      }
    } catch (err: any) {
      error.value = err.message
      console.error('Failed to delete model:', err)
      throw err
    } finally {
      loading.value = false
    }
  }

  async function exportModel(projectId: string, modelId: string, format: 'json' | 'rdf' = 'json') {
    try {
      const response = await api.ontology.exportModel(projectId, modelId, { format, responseType: 'blob' })
      return response
    } catch (err: any) {
      error.value = err.message
      console.error('Failed to export model:', err)
      throw err
    }
  }

  async function importModel(projectId: string, file: File) {
    loading.value = true
    error.value = null

    try {
      const formData = new FormData()
      formData.append('file', file)
      return await api.ontology.importModel(projectId, formData)
    } catch (err: any) {
      error.value = err.message
      console.error('Failed to import model:', err)
      throw err
    } finally {
      loading.value = false
    }
  }

  function clearError() {
    error.value = null
  }

  function reset() {
    modelsRequestCoordinator.invalidate()
    modelRequestCoordinator.invalidate()
    models.value = []
    currentModel.value = null
    currentReleasePackage.value = null
    currentTask.value = null
    validationResult.value = null
    loading.value = false
    error.value = null
  }

  return {
    // State
    models,
    currentModel,
    currentTask,
    validationResult,
    currentReleasePackage,
    loading,
    error,

    // Getters
    classes,
    relations,
    qualityLevel,
    qualityScore,
    passedPrinciples,
    failedPrinciples,

    // Actions
    fetchModels,
    fetchModel,
    validateModel,
    updateModel,
    deleteModel,
    exportModel,
    importModel,
    clearError,
    reset
  }
})

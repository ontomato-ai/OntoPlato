/**
 * 本体模态框状态管理 composable
 * 管理所有模态框的显示/隐藏状态和表单数据
 */
import { ref, reactive } from 'vue'
import { createRelationshipDefinition, createRelationshipMapping } from '../objectRelationshipDefinition.js'

export function useOntologyModals() {
  // ========== 对象模态框 ==========
  const showObjectModal = ref(false)
  const editingObject = ref(null)
  const objectForm = reactive({
    class_name: '',
    class_alias: '',
    entity_type: 'business_entity',
    description: '',
    domain: '',
    semanticLayer: 'DWD',
    source_table: '',
    source_fields: [],
    source_refs: [],
    identity_rule: null,
    identity_validation: null,
  })

  function openCreateObjectModal() {
    editingObject.value = null
    objectForm.class_name = ''
    objectForm.class_alias = ''
    objectForm.entity_type = 'business_entity'
    objectForm.description = ''
    objectForm.domain = ''
    objectForm.semanticLayer = 'DWD'
    objectForm.source_table = ''
    objectForm.source_fields = []
    objectForm.source_refs = []
    objectForm.identity_rule = null
    objectForm.identity_validation = null
    showObjectModal.value = true
  }

  function openEditObjectModal(cls) {
    editingObject.value = cls
    objectForm.class_name = cls.class_name
    objectForm.class_alias = cls.class_alias || ''
    objectForm.entity_type = cls.entity_type || cls.type || 'business_entity'
    objectForm.description = cls.description || ''
    objectForm.domain = cls.domain || ''
    objectForm.semanticLayer = cls.semanticLayer || 'DWD'
    objectForm.source_table = cls.source_table || cls.sourceTable || ''
    objectForm.source_fields = cls.source_fields || []
    objectForm.source_refs = cloneJson(cls.source_refs || cls.sourceRefs || [], [])
    objectForm.identity_rule = cloneJson(cls.identity_rule || cls.identityRule || cls.primary_key || null, null)
    objectForm.identity_validation = cloneJson(objectForm.identity_rule?.sample_validation || null, null)
    showObjectModal.value = true
  }

  function closeObjectModal() {
    showObjectModal.value = false
    editingObject.value = null
  }

  // ========== 属性模态框 ==========
  const showAttributeModal = ref(false)
  const editingAttribute = ref(null)
  const attributeForm = reactive({
    name: '',
    alias: '',
    type: 'string',
    is_pk: false,
    is_nullable: true,
    description: '',
    source_field: ''
  })

  function openAddAttributeModal() {
    editingAttribute.value = null
    attributeForm.name = ''
    attributeForm.alias = ''
    attributeForm.type = 'string'
    attributeForm.is_pk = false
    attributeForm.is_nullable = true
    attributeForm.description = ''
    attributeForm.source_field = ''
    showAttributeModal.value = true
  }

  function openEditAttributeModal(attr) {
    editingAttribute.value = attr
    attributeForm.name = attr.name
    attributeForm.alias = attr.alias || ''
    attributeForm.type = attr.type || 'string'
    attributeForm.is_pk = attr.is_pk || false
    attributeForm.is_nullable = attr.is_nullable !== false
    attributeForm.description = attr.description || ''
    attributeForm.source_field = attr.source_field || ''
    showAttributeModal.value = true
  }

  function closeAttributeModal() {
    showAttributeModal.value = false
    editingAttribute.value = null
  }

  // ========== 关系模态框 ==========
  const showRelationModal = ref(false)
  const editingRelation = ref(null)
  const relationForm = reactive({
    from_class: '',
    to_class: '',
    edge_name: '',
    edge_alias: '',
    name: '',
    predicate: '',
    description: '',
    cardinality: null,
    direction: 'forward',
    materialization_mode: 'deferred',
    relationship_definition: createRelationshipDefinition(),
    relationship_mapping: createRelationshipMapping(),
    materialization_status: 'pending',
    semantic_strength: 'medium',
    decision_reason: '',
    evidence_refs: [],
    source_field_refs: [],
    source_fields: [],
    source_scope_hash: '',
    schema_fingerprint: '',
    validation_evidence: null,
    relationship_rule: {}
  })

  function cloneJson(value, fallback) {
    if (value === undefined || value === null) return fallback
    try {
      return JSON.parse(JSON.stringify(value))
    } catch {
      return fallback
    }
  }

  function resetRelationForm(prefill = {}) {
    relationForm.from_class = prefill.from_class || ''
    relationForm.to_class = prefill.to_class || ''
    relationForm.edge_name = ''
    relationForm.edge_alias = ''
    relationForm.name = ''
    relationForm.predicate = ''
    relationForm.description = ''
    relationForm.cardinality = null
    relationForm.direction = 'forward'
    relationForm.materialization_mode = 'deferred'
    relationForm.relationship_definition = createRelationshipDefinition()
    relationForm.relationship_mapping = createRelationshipMapping()
    relationForm.materialization_status = 'pending'
    relationForm.semantic_strength = 'medium'
    relationForm.decision_reason = ''
    relationForm.evidence_refs = []
    relationForm.source_field_refs = []
    relationForm.source_fields = []
    relationForm.source_scope_hash = ''
    relationForm.schema_fingerprint = ''
    relationForm.validation_evidence = null
    relationForm.relationship_compilation = null
    relationForm.validation_result = null
    relationForm.relationship_rule = {}
  }

  function openCreateRelationModal(prefill = {}) {
    editingRelation.value = null
    resetRelationForm(prefill)
    showRelationModal.value = true
  }

  function openAddRelationModal(className) {
    editingRelation.value = null
    resetRelationForm({ from_class: className })
    showRelationModal.value = true
  }

  function openEditRelationModal(rel) {
    editingRelation.value = rel
    relationForm.from_class = rel.from_class
    relationForm.to_class = rel.to_class
    relationForm.edge_name = rel.edge_name || ''
    relationForm.edge_alias = rel.edge_alias || rel.relation_alias || rel.label || ''
    relationForm.name = rel.name || ''
    relationForm.predicate = rel.predicate || ''
    relationForm.description = rel.description || ''
    relationForm.cardinality = rel.cardinality || null
    relationForm.direction = rel.direction || 'forward'
    // Historical relations are conservatively treated as source-backed until
    // a user explicitly changes their declared materialization mode.
    relationForm.materialization_mode = rel.materialization_mode || 'source_backed'
    relationForm.materialization_status = rel.materialization_status
      || (relationForm.materialization_mode === 'semantic_only' ? 'not_required' : 'pending')
    relationForm.semantic_strength = rel.semantic_strength || 'medium'
    relationForm.decision_reason = rel.decision_reason || ''
    relationForm.evidence_refs = cloneJson(rel.evidence_refs || [], [])
    relationForm.source_field_refs = cloneJson(
      rel.source_field_refs || rel.sourceFieldRefs || rel.source_fields || rel.sourceFields || [],
      [],
    )
    relationForm.source_fields = cloneJson(rel.source_fields || rel.sourceFields || [], [])
    relationForm.source_scope_hash = rel.source_scope_hash || rel.sourceScopeHash || ''
    relationForm.schema_fingerprint = rel.schema_fingerprint || rel.schemaFingerprint || ''
    relationForm.validation_evidence = cloneJson(
      (rel.evidence_refs || []).find(item => item?.evidence_type === 'relationship_source_validation') || null,
      null,
    )
    relationForm.relationship_definition = cloneJson(rel.relationship_definition || rel.relationshipDefinition || {}, {})
    relationForm.relationship_mapping = cloneJson(rel.relationship_mapping || rel.relationshipMapping || {}, {})
    relationForm.relationship_compilation = cloneJson(rel.relationship_compilation || null, null)
    relationForm.validation_result = null
    relationForm.prewrite_validation = null
    relationForm.relationship_rule = cloneJson(rel.relationship_rule || rel.relationshipRule || {}, {})
    showRelationModal.value = true
  }

  function closeRelationModal() {
    showRelationModal.value = false
    editingRelation.value = null
  }

  // ========== 域模态框 ==========
  const showDomainModal = ref(false)
  const editingDomain = ref(null)
  const domainForm = reactive({
    name: '',
    description: '',
    color: '#6366f1',
    parent_domain_id: undefined
  })

  function openCreateDomainModal(parentDomainId = undefined) {
    editingDomain.value = null
    domainForm.name = ''
    domainForm.description = ''
    domainForm.color = '#6366f1'
    domainForm.parent_domain_id = parentDomainId
    showDomainModal.value = true
  }

  function openEditDomainModal(domain) {
    editingDomain.value = domain
    domainForm.name = domain.name
    domainForm.description = domain.description || ''
    domainForm.color = domain.color || '#6366f1'
    domainForm.parent_domain_id = domain.parent_domain_id || domain.parentDomainId || undefined
    showDomainModal.value = true
  }

  function closeDomainModal() {
    showDomainModal.value = false
    editingDomain.value = null
  }

  // ========== 版本模态框 ==========
  const showVersionModal = ref(false)
  const showVersionDiffModal = ref(false)

  function openVersionModal() {
    showVersionModal.value = true
  }

  function closeVersionModal() {
    showVersionModal.value = false
  }

  function openVersionDiffModal() {
    showVersionDiffModal.value = true
  }

  function closeVersionDiffModal() {
    showVersionDiffModal.value = false
  }

  // ========== 建模启动模态框 ==========
  const showModelingModal = ref(false)

  function openModelingModal() {
    showModelingModal.value = true
  }

  function closeModelingModal() {
    showModelingModal.value = false
  }

  return {
    // 对象模态框
    showObjectModal,
    editingObject,
    objectForm,
    openCreateObjectModal,
    openEditObjectModal,
    closeObjectModal,

    // 属性模态框
    showAttributeModal,
    editingAttribute,
    attributeForm,
    openAddAttributeModal,
    openEditAttributeModal,
    closeAttributeModal,

    // 关系模态框
    showRelationModal,
    editingRelation,
    relationForm,
    openCreateRelationModal,
    openAddRelationModal,
    openEditRelationModal,
    closeRelationModal,

    // 域模态框
    showDomainModal,
    editingDomain,
    domainForm,
    openCreateDomainModal,
    openEditDomainModal,
    closeDomainModal,

    // 版本模态框
    showVersionModal,
    showVersionDiffModal,
    openVersionModal,
    closeVersionModal,
    openVersionDiffModal,
    closeVersionDiffModal,

    // 建模启动模态框
    showModelingModal,
    openModelingModal,
    closeModelingModal
  }
}

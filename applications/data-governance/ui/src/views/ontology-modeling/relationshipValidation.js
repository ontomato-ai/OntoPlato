import { isObjectRelationship, relationshipAttributeOptions, relationshipDefinitionIssues } from './objectRelationshipDefinition.js'

// 新建关系只检查业务引用，后台任务始终读取已保存的关系。
export async function validateObjectRelationship({ form, classes }) {
  const issues = relationshipDefinitionIssues(form.relationship_definition,
    relationshipAttributeOptions(classes, form.from_class), relationshipAttributeOptions(classes, form.to_class))
  return { local: true, definition_valid: !issues.length, instances_verified: false, issues }
}

const ACTIVE_JOB_STATES = new Set(['queued', 'running'])
export const isActiveRelationshipValidation = job => ACTIVE_JOB_STATES.has(job?.status)

export async function pollRelationshipValidation({
  api, projectId, ontologyId, relationshipKey, action = 'read', isCurrent = () => true,
  checkScope = 'sample', onJob = () => {}, pause = () => new Promise(resolve => setTimeout(resolve, 1500)),
}) {
  if (!isCurrent()) return null
  const args = [projectId, ontologyId, relationshipKey]
  if (checkScope !== 'sample') args.push(checkScope)
  const method = { start: 'validateRelation', retry: 'retryRelationValidation', read: 'getRelationValidation' }[action]
  let response = await api[method](...args)
  while (isCurrent()) {
    const job = response
    onJob(job)
    if (!isActiveRelationshipValidation(job)) return job
    await pause()
    if (!isCurrent()) break
    response = await api.getRelationValidation(...args)
  }
  return null
}

export function relationshipValidationJobView(job) {
  const result = job?.result || {}
  const evidence = result.validation_evidence || {}
  const accepted = ['not_required', 'deferred'].includes(result.materialization_status)
  const verified = result.instances_verified === true || result.materialization_status === 'validated'
  let state = job?.status || 'not_started'
  if (state === 'completed' && !verified && !accepted) {
    state = result.materialization_status === 'blocked' || result.definition_valid === false ? 'blocked' : 'partial'
    const assessment = job?.cardinality_assessment?.status
    if (assessment === 'awaiting_binding' || assessment === 'possible_conflict') state = 'partial'
  }
  const reasonLabels = {
    inputs_changed: '关系或来源已变更，请重新检查。',
    timeout: '本次检查超时，请重试。',
    validation_failed: '后台检查遇到错误，请重试。',
    worker_lost: '后台检查中断，请重试。',
    endpoint_presence_not_verified: '本次读取未能确认两端对象相连。',
  }
  const reasons = [...new Set([job?.reason, job?.error, result.message, ...(result.issues || []).map(item => item?.message)]
    .filter(value => typeof value === 'string' && value.trim())
    .map(value => reasonLabels[value] || value))]
  return {
    state,
    canRetry: job?.retryable ?? ['failed', 'stale', 'partial', 'blocked'].includes(state),
    reasons,
    observedAt: evidence.validated_at || job?.finished_at || null,
    sampledRows: evidence.sample_evidence?.sampled_rows ?? null,
    sampleLimit: evidence.sample_size ?? null,
    observedEdges: evidence.relation_fetch?.stats?.edge_count ?? null,
  }
}

export function applyRelationshipValidation(form, result) {
  form.validation_result = result
  for (const key of ['materialization_status', 'relationship_compilation', 'validation_evidence', 'evidence_refs']) {
    if (result[key] !== undefined) form[key] = result[key]
  }
}

export function relationshipValidationSummary(result = {}) {
  if (result.local) return result.definition_valid
    ? '连接条件检查通过。这条关系还未保存，也还没有检查来源数据。保存后可验证连接。'
    : `连接条件不完整：${result.issues?.length || 0} 处引用无效，请选择两端都存在的业务属性。`
  if (result.found === false) return '找不到这条关系，无法检查。请关闭弹窗后重新打开关系。'
  if (result.definition_valid === false) return result.message || result.issues?.[0]?.message || '连接设置有问题，请检查关系两端的对象和业务属性。'
  if (result.instances_verified === true || (result.instances_verified == null
      && result.validation_evidence?.relation_fetch?.endpoint_presence_verified === true
      && result.validation_evidence.relation_fetch.stats?.edge_count > 0)) return '受控样本中已观察到连接实例。'
  if (result.materialization_status === 'not_required') return '当前设置不生成关系数据，无需检查来源数据。'
  if (relationshipSourceSetupNeeded(result)) return relationshipSourceSetupSummary
  if (relationshipDataSetupPending(result)) return relationshipDataSetupSummary
  if (result.materialization_status === 'stale') return '当前没有可用的连接检查结果。需要生成关系数据时，请核对来源和连接条件后再验证。'
  if (result.definition_valid === true) return result.passed === false
    ? '连接条件本身没有问题，但来源数据检查没有通过。请查看具体原因后修正并重新检查。'
    : '连接条件检查通过，但还没有确认来源数据中的两端对象能否连上。点击“保存并验证连接”重新检查。'
  if (result.passed === false) return result.message || result.issues?.[0]?.message || '这次没有通过关系检查，请查看具体原因后修正。'
  return result.message || '目前没有可用的检查结果，暂时无法确认这条关系是否能连通。请重新检查。'
}

export function relationshipDependencies(relation = {}) {
  const result = relation.validation_result || {}
  const compilation = result.relationship_compilation || relation.relationship_compilation || {}
  return Array.isArray(compilation.dependencies) ? compilation.dependencies : []
}

const SOURCE_SETUP_CODES = new Set(['mapping_required', 'mapping_source_required', 'source_schema_required'])

export function relationshipSourceSetupNeeded(relation = {}) {
  return relationshipDependencies(relation).some(item => SOURCE_SETUP_CODES.has(item?.code))
}

export function relationshipDataSetupPending(relation = {}) {
  const mode = relation.relationship_definition?.realization
  if (mode && mode !== 'materialize') return false
  const compilation = relation.validation_result?.relationship_compilation || relation.relationship_compilation
  return relationshipDependencies(relation).length > 0 || ['pending', 'unsupported'].includes(compilation?.status)
}

function relationshipFeedbackDetail(feedback = {}, translate = text => text) {
  const reasons = [...new Set((feedback.dependencies || []).map(item => relationshipDependencyLabel(item, { concise: true })))].slice(0, 3)
  return reasons.length ? reasons.map(reason => translate(reason)).join(' ') : feedback.message || ''
}

export function relationshipSaveFeedback(saved = {}, translate = text => text) {
  const direct = saved?.binding_feedback
  if (direct) {
    const detail = relationshipFeedbackDetail(direct, translate)
    return detail ? `${translate('关系定义已保存，暂不能生成关系数据。')} ${detail}` : ''
  }
  const feedbackMap = saved?.relationship_binding_feedback
  if (!feedbackMap || typeof feedbackMap !== 'object' || Array.isArray(feedbackMap)) return ''
  const entries = Object.entries(feedbackMap).filter(([, feedback]) => feedback && typeof feedback === 'object')
  const details = entries.map(([key, feedback]) => {
    const detail = relationshipFeedbackDetail(feedback, translate)
    return detail ? `${key}：${detail}` : ''
  }).filter(Boolean)
  if (!details.length) return ''
  const suffix = details.length > 3 ? translate('还有其他关系需要处理，请在关系编辑中查看。') : ''
  return `${translate('关系定义已保存。批量写入时，以下关系暂不能生成关系数据。')} ${details.slice(0, 3).join(' ')} ${suffix}`.trim()
}

export const relationshipDataSetupSummary = '这条关系设为「按数据生成」，但当前连接设置还不能用来生成关系数据。'
export const relationshipModelOnlyAdvice = '可保留当前生成方式并发布本体；补齐连接设置后，系统会自动检查来源样本。'

export const relationshipSourceSetupSummary = '这条关系设为「按数据生成」，但目前缺少可用的来源字段。'

export const relationshipSourceSetupAdvice = '当前可以发布本体。需要生成关系数据时，为列出的属性或关联表绑定来源字段，系统会自动复查这条关系。'

export function relationshipDependencyLabel(item = {}, { objectName = '', attributeName = '', concise = false } = {}) {
  const sides = { source: '源对象', target: '目标对象', source_row: '源对象', target_row: '目标对象', association_row: '关联表', association: '关联表' }
  const side = sides[item.side] || ''
  const attribute = attributeName || item.attribute
  if ((item.code === 'mapping_required' || item.code === 'mapping_source_required') && attribute) {
    const owner = objectName ? `「${objectName}」的` : side ? `${side}的` : ''
    return `${owner}属性「${attribute}」没有可用的来源字段。`
  }
  const names = {
    identity_required: '对象还没有能区分每条记录的标识，请先设置对象身份。', mapping_required: '用于生成关系数据的属性缺少来源字段。', match_required: '还没有设置用哪些业务属性连接两端对象。',
    mapping_ambiguous: '这个属性对应多个来源字段，请确认要使用哪一个。', mapping_transform_unsupported: '这个字段需要的转换方式暂不支持，请改用支持的来源或转换方式。', mapping_identity_source_unsupported: '对象标识使用了当前关系生成方式不支持的来源。',
    mapping_identity_source_required: '对象标识还没有设置来源字段，请先补充对象身份信息。', mapping_identity_source_ambiguous: '对象标识对应多个来源，请先确认使用哪张表。',
    value_binding_unsupported: '这个属性不是单个字段值，当前关系生成方式无法读取。',
    identity_primary_table_unsupported: '对象标识所在的来源表当前不可用，请检查对象的身份设置。',
    mapping_multisource_unsupported: '这个属性来自多个来源，当前关系生成方式无法处理。',
    mapping_source_required: '用于生成关系数据的属性没有可用的来源字段。',
    scope_excluded: '这个来源不在当前建模范围内，请调整范围或重新选择来源。',
    source_schema_required: '找不到对应的来源表或字段，请检查数据来源结构并重新选择。',
    join_type_unsupported: '两边字段类型不兼容，请选择类型相容的字段。',
    relationship_endpoint_mismatch: '连接条件没有把关系两端的对象连起来，请检查连接字段。',
    relationship_rule_endpoint_mismatch: '连接条件没有把关系两端的对象连起来，请补全缺少的连接条件。',
    identity_reference_evidence_required: '缺少业务属性引用对方对象唯一标识的来源依据，请核对数据来源的关系信息。',
    identity_reference_evidence_conflict: '来源中有相互冲突的对象引用，请确认哪条来源关系有效。',
    identity_reference_invalid_keys: '引用字段与对应对象的唯一标识未能完整对应，请核对字段映射。',
    identity_reference_components_required: '引用字段没有覆盖对方对象唯一标识的全部字段，请补齐匹配条件。',
    identity_reference_source_unsupported: '无法确定引用字段在对象主表中的来源，请核对字段映射。',
    identity_reference_direction_required: '无法确定哪一端引用另一端的唯一标识，请核对业务属性与来源信息。',
  }
  if (concise) return names[item.code] || '请核对两端对象的业务属性及其数据来源。'
  const location = [item.schema_name, item.table_name, item.field_name].filter(Boolean).join('.')
  const detailParts = [sides[item.side] || '', item.datasource_name || '', location,
    item.attribute, ...(Array.isArray(item.fields) ? item.fields : []),
    Array.isArray(item.types) && item.types.some(Boolean) ? `字段类型：${item.types.map(value => value || '未知').join(' / ')}` : '']
    .filter(Boolean)
  const technical = [item.datasource_id ? `数据来源编号 ${item.datasource_id}` : '', item.resource_key].filter(Boolean).join(' · ')
  const detail = !names[item.code] && (item.message || item.code)
    ? `检查详情：${item.message || item.code}`
    : ''
  return [names[item.code] || '这条关系还需要处理。', detailParts.join(' · '), technical, detail].filter(Boolean).join(' · ')
}

export function objectRelationshipPresentation(relation = {}) {
  if (!isObjectRelationship(relation.relationship_definition)) return null
  const mode = relation.relationship_definition.realization
  const result = relation.validation_result || relation.validation_evidence || {}
  const status = String(relation.materialization_status || '').trim().toLowerCase()
  const hasValidationResult = result.definition_valid !== undefined || result.instances_verified !== undefined
  return {
    modeLabel: ({ deferred: '稍后设置关系数据', semantic_only: '只记录关系含义，不生成关系数据', materialize: '根据来源数据生成关系数据' })[mode] || '关系数据生成方式待确认',
    statusLabel: relationshipDataSetupPending(relation)
      ? (relationshipSourceSetupNeeded(relation) ? relationshipSourceSetupSummary : relationshipDataSetupSummary)
      : status === 'stale' ? relationshipValidationSummary({ materialization_status: status })
      : hasValidationResult ? relationshipValidationSummary(result)
      : ({
        validated: '受控样本中已观察到连接实例',
        blocked: '上次检查发现问题，请查看详情并重新检查',
        pending: '尚未检查来源数据，请保存并验证连接',
        not_required: '不生成关系数据',
      })[status] || '目前没有可用的检查结果，暂时无法确认连接情况。请保存并验证连接。',
    statusColor: result.instances_verified === true ? 'success' : 'default',
    isSourceBacked: false, hasDriver: false, driverTable: '',
  }
}

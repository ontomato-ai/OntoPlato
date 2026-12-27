// Shared operation gate used by both fused entrypoints. It never infers an ontology
// from the project, never treats an empty response as success, and never retries.
export const PLATFORM_ONTOLOGY_SELECTION_REQUIRED = 'PLATFORM_ONTOLOGY_SELECTION_REQUIRED'
export const PLATFORM_ONTOLOGY_PUBLISH_EMPTY_RECEIPT = 'PLATFORM_ONTOLOGY_PUBLISH_EMPTY_RECEIPT'
export const PLATFORM_ONTOLOGY_PUBLISH_UNVERIFIED = 'PLATFORM_ONTOLOGY_PUBLISH_UNVERIFIED'
export const PLATFORM_ONTOLOGY_PUBLISH_INVALID_PREVIEW = 'PLATFORM_ONTOLOGY_PUBLISH_INVALID_PREVIEW'
export const PLATFORM_ONTOLOGY_CONTEXT_CHANGED = 'PLATFORM_ONTOLOGY_CONTEXT_CHANGED'
export const PLATFORM_ONTOLOGY_CONTEXT_CHANGED_AFTER_DISPATCH = 'PLATFORM_ONTOLOGY_CONTEXT_CHANGED_AFTER_DISPATCH'

const HASH = /^[a-f0-9]{64}$/
const WRITE_PLANS = new Set(['create_object', 'create_attribute', 'create_relationship'])
const STAGE_STEP_KINDS = new Set([
  ...WRITE_PLANS, 'update_object', 'update_attribute', 'update_relationship',
  'delete_relationship', 'delete_attribute', 'delete_object',
])
const PLAN_MODES = new Set(['blocked', 'noop', 'staged'])
const PLAN_KINDS = new Set(['blocked', 'noop', ...STAGE_STEP_KINDS])
const ATTRIBUTION_STATUSES = new Set(['verified', 'unavailable', 'incomplete'])

const fixedError = (code, message, details) => Object.assign(new Error(message), { code, ...(details ? { details } : {}) })
const isRecord = value => !!value && typeof value === 'object' && !Array.isArray(value)
const isId = value => Number.isSafeInteger(value) && value > 0
const isCount = value => Number.isSafeInteger(value) && value >= 0
const isHash = value => typeof value === 'string' && HASH.test(value)

export function platformOntologyBlockerMessage(value, fallback = '当前不能安全发布本体定义，未写入任何内容。') {
  const message = value && typeof value === 'object' && typeof value.message === 'string' ? value.message.trim() : ''
  return message && !/https?:\/\/|\/api\/|stack|exception|traceback/i.test(message) ? message : fallback
}

export function validatePlatformOntologySelection(ontologyId) {
  if (!Number.isSafeInteger(ontologyId) || ontologyId <= 0) {
    throw fixedError(PLATFORM_ONTOLOGY_SELECTION_REQUIRED, '请先明确选择要发布的格物本体；未写入任何内容。')
  }
  return ontologyId
}

function invalidPreview(message) {
  throw fixedError(PLATFORM_ONTOLOGY_PUBLISH_INVALID_PREVIEW,
    `平台本体预检回执不符合确认契约：${message}；未写入任何内容。`)
}

function validateStagedPlan(preview, ontologyId, action, planId) {
  const plan = preview.publishPlan
  if (!isRecord(plan) || plan.version !== 1 || !isHash(plan.hash) || !PLAN_MODES.has(plan.mode) ||
      !isId(plan.projectId) || !isId(plan.ontologyId) || typeof plan.ownerId !== 'string' || !plan.ownerId ||
      typeof plan.domainId !== 'string' || !plan.domainId || typeof plan.sourceVersion !== 'string' || !plan.sourceVersion ||
      !isHash(plan.sourceDigest) || !isHash(plan.platformDigest) || !isHash(plan.attributionDigest) ||
      !Array.isArray(plan.definitionKeys) || !Array.isArray(plan.steps) || !Array.isArray(plan.blockers) ||
      typeof plan.destructive !== 'boolean' || !Array.isArray(plan.destructiveDefinitionKeys) ||
      !isRecord(plan.constraints) || !isRecord(plan.platformVersion) ||
      plan.platformVersion.available !== false || plan.platformVersion.digest !== plan.platformDigest ||
      typeof plan.summary !== 'string' || !plan.summary.trim()) {
    invalidPreview('分步发布计划结构不完整')
  }
  const blockedPreview = preview.blockers.length > 0 || preview.plan.kind === 'blocked' || preview.capability.available === false
  if (plan.projectId !== preview.projectId || plan.ontologyId !== ontologyId) {
    invalidPreview('分步发布计划与当前预检目标不一致')
  }
  if (!blockedPreview) {
    const sourceMatchesPlan = plan.sourceVersion === preview.sourceVersion && plan.sourceDigest === preview.draftDigest
    const currentPlatformIsPlanPrefix = plan.platformDigest === preview.platformDigest ||
      plan.steps.some(step => step.afterDigest === preview.platformDigest)
    if (action === 'start' && (!sourceMatchesPlan || plan.platformDigest !== preview.platformDigest ||
        plan.attributionDigest !== preview.attribution.digest)) {
      invalidPreview('新建分步计划与当前本体预检快照不一致')
    }
    if (action === 'resume' && (!sourceMatchesPlan || !currentPlatformIsPlanPrefix)) {
      invalidPreview('继续分步发布所依据的冻结工作稿或当前回读前缀不一致')
    }
  }
  if (plan.definitionKeys.some(key => typeof key !== 'string' || !key) ||
      new Set(plan.definitionKeys).size !== plan.definitionKeys.length) {
    invalidPreview('分步发布计划的定义集合无效')
  }
  if (plan.mode === 'blocked') {
    if (!plan.blockers.length || plan.steps.length) invalidPreview('阻断计划缺少阻断原因或仍包含步骤')
  } else if (plan.mode === 'noop') {
    if (plan.blockers.length || plan.steps.length || plan.definitionKeys.length) invalidPreview('无需写入的计划结构不一致')
  } else {
    if (!plan.steps.length || plan.blockers.length) invalidPreview('分步发布计划没有可执行步骤或仍含阻断')
    const seenIds = new Set()
    for (let index = 0; index < plan.steps.length; index += 1) {
      const step = plan.steps[index]
      if (!isRecord(step) || step.index !== index || typeof step.id !== 'string' || !step.id ||
          !STAGE_STEP_KINDS.has(step.kind) || typeof step.operation !== 'string' || !step.operation ||
          typeof step.path !== 'string' || !step.path.startsWith('/ontology/model/') ||
          !isRecord(step.body) || !Array.isArray(step.definitionKeys) || !step.definitionKeys.length ||
          step.definitionKeys.some(key => typeof key !== 'string' || !plan.definitionKeys.includes(key)) ||
          !Array.isArray(step.expectedDefinitions) || step.expectedDefinitions.length !== step.definitionKeys.length ||
          !Array.isArray(step.dependsOn) || step.dependsOn.some(id => typeof id !== 'string' || !id) ||
          typeof step.destructive !== 'boolean' || !isHash(step.requestKey) ||
          !isHash(step.beforeDigest) || !isHash(step.afterDigest) || typeof step.summary !== 'string') {
        invalidPreview(`分步发布计划第 ${index + 1} 步不符合执行契约`)
      }
      if (seenIds.has(step.id)) invalidPreview('分步发布计划包含重复步骤标识')
      seenIds.add(step.id)
      const expectedKeys = new Set()
      const expectedState = step.kind.startsWith('delete_') ? 'removed' : 'present'
      for (const expected of step.expectedDefinitions) {
        if (!isRecord(expected) || typeof expected.key !== 'string' || !step.definitionKeys.includes(expected.key) ||
            expectedKeys.has(expected.key) || expected.state !== expectedState ||
            (expected.state === 'present' && !isRecord(expected.value)) ||
            (expected.state === 'removed' && expected.value !== undefined)) {
          invalidPreview(`分步发布计划第 ${index + 1} 步的定义预期快照不完整`)
        }
        expectedKeys.add(expected.key)
      }
      if (expectedKeys.size !== step.definitionKeys.length) {
        invalidPreview(`分步发布计划第 ${index + 1} 步的定义预期快照不一致`)
      }
    }
    const lastAfter = plan.steps[plan.steps.length - 1].afterDigest
    const plannedKeys = [...new Set(plan.steps.flatMap(step => step.definitionKeys))].sort()
    if (plannedKeys.length !== plan.definitionKeys.length ||
        plannedKeys.some((key, index) => key !== [...plan.definitionKeys].sort()[index])) {
      invalidPreview('分步发布计划的步骤定义集合不一致')
    }
    const destructiveKeys = [...new Set(plan.steps.filter(step => step.destructive).flatMap(step => step.definitionKeys))].sort()
    if (plan.destructive !== (destructiveKeys.length > 0) ||
        destructiveKeys.length !== plan.destructiveDefinitionKeys.length ||
        destructiveKeys.some((key, index) => key !== [...plan.destructiveDefinitionKeys].sort()[index])) {
      invalidPreview('分步发布计划的破坏性步骤标记不一致')
    }
    if (!blockedPreview) {
      const basis = preview.basis
      const basisKeys = isRecord(basis) && Array.isArray(basis.definitionKeys) ? [...basis.definitionKeys].sort() : null
      const planKeys = [...plan.definitionKeys].sort()
      if (!isRecord(basis) || basis.version !== 1 || basis.planHash !== plan.hash ||
          basis.changeSetDigest !== plan.hash || basis.publishPlan?.hash !== plan.hash ||
          basis.expectedPostPlatformDigest !== lastAfter || basis.action !== action ||
          basis.projectId !== plan.projectId || basis.ontologyId !== plan.ontologyId ||
          basis.platformDigest !== preview.platformDigest || basis.sourceVersion !== preview.sourceVersion ||
          basis.sourceDigest !== preview.draftDigest || basis.attributionDigest !== preview.attribution.digest ||
          !basisKeys || basisKeys.length !== planKeys.length ||
          basisKeys.some((key, index) => key !== planKeys[index])) {
        invalidPreview('分步发布确认依据未绑定当前计划、当前回读基线或冻结工作稿')
      }
    }
  }
  if (action === 'start') {
    if (planId !== undefined) invalidPreview('全新预检不能绑定未生成的计划标识')
  } else if (planId !== plan.hash) {
    invalidPreview('继续或停止操作必须绑定当前预检返回的计划标识')
  }
  if (action !== 'start') {
    const progress = preview.activePublish
    if (!isRecord(progress) || progress.planHash !== plan.hash || progress.ownerId !== plan.ownerId ||
        progress.domainId !== plan.domainId || progress.projectId !== plan.projectId || progress.ontologyId !== plan.ontologyId ||
        !Number.isSafeInteger(progress.completedCount) || !Number.isSafeInteger(progress.totalCount) ||
        progress.totalCount !== plan.steps.length || progress.completedCount < 0 || progress.completedCount > plan.steps.length ||
        !Array.isArray(progress.completedStepIds) || !Array.isArray(progress.pendingStepIds) ||
        !Array.isArray(progress.unknownStepIds)) {
      invalidPreview('继续或停止操作缺少同一计划的可核对进度')
    }
    if (!blockedPreview && action === 'resume' && progress.canResume !== true) invalidPreview('当前进度不允许继续执行')
    if (!blockedPreview && action === 'stop' && progress.canStop !== true) invalidPreview('当前进度不允许标记停止')
  }
  return plan
}

function validatePreviewContract(preview, ontologyId) {
  if (!isRecord(preview)) invalidPreview('未收到结构化预检结果')
  if (!isId(preview.projectId)) invalidPreview('缺少有效项目')
  if (!isId(preview.ontologyId) || preview.ontologyId !== ontologyId) invalidPreview('本体标识与当前选择不一致')
  const source = preview.source
  if (!isRecord(source) || typeof source.version !== 'string' || !source.version.trim() || !isHash(source.digest)) {
    invalidPreview('缺少有效工作稿版本或摘要')
  }
  if (preview.sourceVersion !== source.version || !isHash(preview.draftDigest)) invalidPreview('工作稿快照不完整')
  const platform = preview.platform
  if (!isRecord(platform) || !isHash(platform.digest) || typeof platform.complete !== 'boolean' ||
      platform.versionAvailable !== false || !isRecord(platform.counts)) {
    invalidPreview('缺少可核验的平台正式定义快照')
  }
  if (preview.platformDigest !== platform.digest || preview.platformVersionAvailable !== false) {
    invalidPreview('平台摘要或版本契约不一致')
  }
  const attribution = preview.attribution
  if (!isRecord(attribution) || !ATTRIBUTION_STATUSES.has(attribution.status) ||
      attribution.source !== 'positive-publish-confirmation' || !isCount(attribution.recordCount) ||
      !isCount(attribution.definitionKeyCount) || !Array.isArray(attribution.conflictingKeys) ||
      !Array.isArray(attribution.unverifiedMatched) || !isHash(attribution.digest)) {
    invalidPreview('缺少可核验的正向发布归属快照')
  }
  if (!isRecord(preview.diff)) invalidPreview('缺少对象、属性、关系差异')
  for (const kind of ['objects', 'attributes', 'relationships']) {
    const part = preview.diff[kind]
    if (!isRecord(part) || !['added', 'modified', 'removed', 'unattributed'].every(key => Array.isArray(part[key]))) {
      invalidPreview(`差异结构 ${kind} 不完整`)
    }
  }
  if (!isRecord(preview.counts) || !['added', 'modified', 'removed', 'unattributed', 'constraintsUnknown'].every(key => isCount(preview.counts[key]))) {
    invalidPreview('差异计数不完整')
  }
  if (!Array.isArray(preview.blockers) || preview.zeroWrites !== true) invalidPreview('缺少阻断列表或只读标记')
  if (!isRecord(preview.plan) || typeof preview.plan.kind !== 'string' || !PLAN_KINDS.has(preview.plan.kind) ||
      !Array.isArray(preview.plan.addedKeys)) {
    invalidPreview('缺少可识别的发布计划')
  }
  if (!isRecord(preview.capability) || typeof preview.capability.available !== 'boolean') invalidPreview('缺少能力状态')
  const staged = preview.publishPlan !== undefined
  if (staged) {
    const action = arguments[2] || 'start'
    const planId = arguments[3]
    validateStagedPlan(preview, ontologyId, action, planId)
  } else if (!WRITE_PLANS.has(preview.plan.kind) && preview.plan.kind !== 'blocked' && preview.plan.kind !== 'noop') {
    invalidPreview('缺少可识别的单次写入范围')
  }
  if (preview.plan.kind === 'blocked' || preview.blockers.length || preview.capability.available === false) return
  if (staged && preview.publishPlan.mode === 'noop') return
  const basis = preview.basis
  if (!isRecord(basis) || basis.version !== 1 || basis.projectId !== preview.projectId ||
      basis.ontologyId !== ontologyId || !isHash(basis.basisDigest) || !isHash(basis.attributionDigest) ||
      !isHash(basis.sourceDigest) || !isHash(basis.platformDigest) || !Array.isArray(basis.definitionKeys)) {
    invalidPreview('缺少与当前选择和本体一致的确认依据')
  }
  const plannedKeys = preview.plan.addedKeys
  if (!Array.isArray(plannedKeys) || plannedKeys.some(key => typeof key !== 'string') ||
      new Set(plannedKeys).size !== plannedKeys.length || plannedKeys.some(key => !basis.definitionKeys.includes(key))) {
    invalidPreview('确认依据与写入计划中的定义不一致')
  }
  if (staged && preview.publishPlan.mode === 'staged') {
    const completedCount = Number(preview.activePublish?.completedCount ?? 0)
    const expectedStep = preview.publishPlan.steps[completedCount]
    if (!expectedStep || preview.plan.kind !== expectedStep.kind || preview.plan.operation !== expectedStep.operation ||
        preview.plan.path !== expectedStep.path || JSON.stringify(preview.plan.body) !== JSON.stringify(expectedStep.body) ||
        plannedKeys.length !== expectedStep.definitionKeys.length ||
        expectedStep.definitionKeys.some(key => !plannedKeys.includes(key))) {
      invalidPreview('当前执行步骤与分步计划进度不一致')
    }
  } else if (basis.definitionKeys.length !== plannedKeys.length ||
      plannedKeys.some(key => !basis.definitionKeys.includes(key))) {
    invalidPreview('确认依据与写入计划中的定义不一致')
  }
  if (!staged && WRITE_PLANS.has(preview.plan.kind) && basis.definitionKeys.length === 0) {
    invalidPreview('写入计划没有绑定任何定义')
  }
  if (!isRecord(preview.plan.basis) || preview.plan.basis.basisDigest !== basis.basisDigest) {
    invalidPreview('发布计划缺少与当前确认一致的依据')
  }
}

function assertCurrentBeforeDispatch(isCurrent) {
  if (isCurrent() === false) {
    throw fixedError(PLATFORM_ONTOLOGY_CONTEXT_CHANGED,
      '当前本体或页面上下文已切换，旧预检不会继续发起确认或写入；未写入任何内容。')
  }
}

function assertCurrentAfterDispatch(isCurrent, ontologyId, result) {
  if (isCurrent() === false) {
    throw fixedError(PLATFORM_ONTOLOGY_CONTEXT_CHANGED_AFTER_DISPATCH,
      '平台写入调用已返回，但当前本体或页面上下文已切换。旧结果不会应用到当前页面，也不能证明本次没有写入；请回到原上下文只读核对正式本体，不要重复提交。',
      { dispatched: true, ontologyId, result })
  }
}

export async function publishPlatformOntologyThroughBridge(bridge, options = {}) {
  const ontologyId = validatePlatformOntologySelection(Number(options?.ontologyId))
  const action = options?.action === undefined ? 'start' : options.action
  if (!['start', 'resume', 'stop'].includes(action)) {
    throw fixedError(PLATFORM_ONTOLOGY_PUBLISH_INVALID_PREVIEW, '发布动作无法识别；未写入任何内容。')
  }
  const planId = options?.planId
  if (planId !== undefined && !isHash(planId)) {
    throw fixedError(PLATFORM_ONTOLOGY_PUBLISH_INVALID_PREVIEW, '分步发布计划标识无效；未写入任何内容。')
  }
  if (action === 'start' && planId !== undefined) {
    throw fixedError(PLATFORM_ONTOLOGY_PUBLISH_INVALID_PREVIEW, '开始发布不能携带旧计划标识；未写入任何内容。')
  }
  if (action !== 'start' && planId === undefined) {
    throw fixedError('PLATFORM_ONTOLOGY_PUBLISH_PLAN_REQUIRED', '继续或停止前必须明确选择分步发布计划；未写入任何内容。')
  }
  const isCurrent = typeof options?.isCurrent === 'function' ? options.isCurrent : () => true
  if (!bridge || typeof bridge.previewPlatformOntologyPublish !== 'function') {
    throw fixedError('PLATFORM_ONTOLOGY_BRIDGE_UNAVAILABLE', '当前面板未接入平台本体发布核对；未写入任何内容。')
  }
  const previewOptions = action === 'start' ? undefined : { action, planId }
  const preview = previewOptions
    ? await bridge.previewPlatformOntologyPublish(ontologyId, previewOptions)
    : await bridge.previewPlatformOntologyPublish(ontologyId)
  validatePreviewContract(preview, ontologyId, action, planId)
  assertCurrentBeforeDispatch(isCurrent)
  const stagedPlan = isRecord(preview.publishPlan) ? preview.publishPlan : null
  if (stagedPlan && action !== 'start' && preview.activePublish?.planHash !== stagedPlan.hash) {
    invalidPreview('继续或停止返回的计划与所选计划不一致')
  }
  if (preview.plan.kind === 'blocked' || preview.blockers.length || (stagedPlan && stagedPlan.mode === 'blocked')) {
    const source = preview.blockers[0] || preview.blocker || stagedPlan?.blockers?.[0] || {
      code: 'PLATFORM_ONTOLOGY_PUBLISH_BLOCKED',
      message: '当前差异不能按已确认范围安全发布，未写入任何内容。',
    }
    return {
      preview,
      status: 'blocked',
      blocked: true,
      activePublish: preview.activePublish || null,
      blocker: { ...source, message: platformOntologyBlockerMessage(source) },
    }
  }
  if (preview.plan.kind === 'noop' || stagedPlan?.mode === 'noop') {
    return {
      preview,
      status: 'noop',
      blocked: false,
      result: null,
      message: preview.plan.summary || stagedPlan?.summary || '当前没有需要写入的差异，本次未写入。',
    }
  }
  if (preview.capability.available === false) {
    const source = preview.blocker || { code: 'PLATFORM_ONTOLOGY_PUBLISH_BLOCKED', message: '当前不能安全发布本体定义，未写入任何内容。' }
    return {
      preview,
      status: 'blocked',
      blocked: true,
      activePublish: preview.activePublish || null,
      blocker: { ...source, message: platformOntologyBlockerMessage(source) },
    }
  }
  if (typeof bridge.publishPlatformOntology !== 'function') {
    throw fixedError('PLATFORM_ONTOLOGY_BRIDGE_UNAVAILABLE', '当前面板未接入平台本体发布写入；未写入任何内容。')
  }
  if (!stagedPlan) {
    if (!WRITE_PLANS.has(preview.plan.kind)) {
      throw fixedError(PLATFORM_ONTOLOGY_PUBLISH_UNVERIFIED, '平台核对结果缺少可识别的单次写入范围；未写入任何内容。')
    }
  } else {
    if (stagedPlan.mode !== 'staged' || !isRecord(preview.activePublish) && action !== 'start') {
      throw fixedError(PLATFORM_ONTOLOGY_PUBLISH_INVALID_PREVIEW, '分步发布预检缺少可执行计划或持久化进度；未写入任何内容。')
    }
  }
  assertCurrentBeforeDispatch(isCurrent)
  const result = previewOptions
    ? await bridge.publishPlatformOntology(ontologyId, previewOptions)
    : await bridge.publishPlatformOntology(ontologyId)
  assertCurrentAfterDispatch(isCurrent, ontologyId, result)
  if (!isRecord(result) || typeof result.status !== 'string') {
    throw fixedError(PLATFORM_ONTOLOGY_PUBLISH_EMPTY_RECEIPT, '平台未返回可核验的写入回执，请核对正式本体，不要重复提交。')
  }
  if (result.status === 'stopped') {
    const state = result.planState
    const planSteps = stagedPlan?.steps || []
    const knownIds = new Set(planSteps.map(step => step.id))
    const completedIds = Array.isArray(state?.completedStepIds) ? state.completedStepIds : null
    const unknownIds = Array.isArray(state?.unknownStepIds) ? state.unknownStepIds : null
    const attribution = result.attribution
    if (result.applied !== false || !isRecord(state) || state.status !== 'stopped' ||
        result.planHash !== stagedPlan?.hash || state.planHash !== stagedPlan?.hash ||
        result.verification?.complete === true || !completedIds || !unknownIds ||
        state.completedCount !== completedIds.length || state.completedCount > planSteps.length ||
        completedIds.some((id, index) => id !== planSteps[index]?.id) ||
        unknownIds.some(id => completedIds.includes(id)) ||
        completedIds.some(id => !knownIds.has(id)) || unknownIds.some(id => !knownIds.has(id)) ||
        (isRecord(attribution) && (attribution.attributable === true || (Array.isArray(attribution.definitionKeys) && attribution.definitionKeys.length > 0)))) {
      throw fixedError(PLATFORM_ONTOLOGY_PUBLISH_UNVERIFIED, '平台停止回执与当前计划不一致或把未知步骤计为完成，请刷新核对，不要重复提交。')
    }
    return {
      preview, status: 'stopped', blocked: false, result, activePublish: state,
      message: result.message || '分步发布已停止；已确认完成范围与未知/未完成范围不同，未知步骤不计为完成，平台不会自动继续。',
    }
  }
  if (result.status === 'already_synchronized') {
    if (result.applied !== false || result.verification?.platformReadback !== true || result.verification?.complete !== true) {
      throw fixedError(PLATFORM_ONTOLOGY_PUBLISH_UNVERIFIED, '平台只返回了未核验的已匹配状态，请核对正式本体，不要重复提交。')
    }
    return {
      preview,
      status: 'already_synchronized',
      blocked: false,
      result,
      activePublish: result.planState || null,
      message: '平台正式定义当前已匹配，但本次没有执行写入，不建立归属；请只读核对结果。',
    }
  }
  if (result.status !== 'executed' || typeof result.applied !== 'boolean' || result.verification?.platformReadback !== true) {
    throw fixedError(PLATFORM_ONTOLOGY_PUBLISH_UNVERIFIED, '平台未返回可归因且已核验的写入回执，请只读核对正式本体，不要重复提交。')
  }
  if (stagedPlan) {
    const state = result.planState
    if (result.planHash !== stagedPlan.hash || !isRecord(state) || state.planHash !== stagedPlan.hash ||
        state.completedCount > state.totalCount || state.totalCount !== stagedPlan.steps.length) {
      throw fixedError(PLATFORM_ONTOLOGY_PUBLISH_UNVERIFIED, '平台分步回执缺少与当前计划一致的进度，请只读核对，不要重复提交。')
    }
    if (result.verification.complete !== true || state.status !== 'completed' || state.completedCount !== stagedPlan.steps.length) {
      return {
        preview,
        status: 'partial',
        blocked: false,
        result,
        activePublish: state,
        warning: {
          code: 'PLATFORM_ONTOLOGY_PUBLISH_PARTIAL',
          message: result.message || `分步发布仅完成 ${state.completedCount}/${stagedPlan.steps.length} 步，平台可能已部分生效；请核对后再决定继续或停止。`,
        },
      }
    }
    const attribution = result.attribution
    const deletedKeys = new Set(stagedPlan.steps.filter(step => step.kind.startsWith('delete_')).flatMap(step => step.definitionKeys))
    const expectedAttributionKeys = [...new Set(stagedPlan.steps
      .filter(step => !step.kind.startsWith('delete_'))
      .flatMap(step => step.definitionKeys).filter(key => !deletedKeys.has(key)))].sort()
    const completedIds = Array.isArray(state.completedStepIds) ? state.completedStepIds : []
    const unknownIds = Array.isArray(state.unknownStepIds) ? state.unknownStepIds : []
    const actualAttributionKeys = isRecord(attribution) && Array.isArray(attribution.definitionKeys)
      ? [...attribution.definitionKeys].sort() : null
    if (!isRecord(attribution) || attribution.attributable !== expectedAttributionKeys.length > 0 ||
        !actualAttributionKeys || attribution.basisDigest !== preview.basis.basisDigest ||
        actualAttributionKeys.length !== expectedAttributionKeys.length ||
        actualAttributionKeys.some((key, index) => key !== expectedAttributionKeys[index]) ||
        completedIds.length !== stagedPlan.steps.length ||
        stagedPlan.steps.some((step, index) => completedIds[index] !== step.id) ||
        unknownIds.length > 0 || state.failedStepId != null) {
      throw fixedError(PLATFORM_ONTOLOGY_PUBLISH_UNVERIFIED, '整套步骤已回读一致，但无法按当前定义回读建立完成归属；未建立完成归属，请只读核对，不要重复提交。')
    }
    return { preview, status: 'executed', blocked: false, result, activePublish: state }
  }
  if (result.applied !== true) {
    throw fixedError(PLATFORM_ONTOLOGY_PUBLISH_UNVERIFIED, '平台未返回可归因且已核验的写入回执，请只读核对正式本体，不要重复提交。')
  }
  const attribution = result.attribution
  if (!isRecord(attribution) || attribution.attributable !== true || !Array.isArray(attribution.definitionKeys) ||
      attribution.definitionKeys.length === 0 || attribution.basisDigest !== preview.basis.basisDigest ||
      attribution.definitionKeys.some(key => typeof key !== 'string' || !preview.basis.definitionKeys.includes(key))) {
    throw fixedError(PLATFORM_ONTOLOGY_PUBLISH_UNVERIFIED, '平台目标状态可能已匹配，但无法归因到本次确认执行；未建立归属，请只读核对，不要重复提交。')
  }
  if (result.verification.complete !== true) {
    return {
      preview,
      status: 'needs_review',
      blocked: false,
      result,
      warning: {
        code: 'PLATFORM_ONTOLOGY_PUBLISH_READBACK_PARTIAL',
        message: platformOntologyBlockerMessage(result, '平台已回读确认写入结果，但当前工作稿已变化；请刷新核对，不要重复提交。'),
      },
    }
  }
  return { preview, status: 'executed', blocked: false, result }
}

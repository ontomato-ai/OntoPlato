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
  ...WRITE_PLANS, 'append_json_rule', 'update_object', 'update_attribute', 'update_relationship',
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

const waiting = '上次发布结果尚未确认，未重复提交。'

function publishIssue(issue, progress) {
  const code = String(issue?.code || '')
  if (code === 'PLATFORM_ONTOLOGY_PUBLISH_IN_FLIGHT' || progress?.status === 'unknown' || progress?.status === 'in-flight' ||
      progress?.unknownStepIds?.length || issue?.outcomeKind === 'unknown' ||
      /OUTCOME_UNKNOWN|PUBLISH_UNVERIFIED|EMPTY_RECEIPT|UNSETTLED|AFTER_DISPATCH/.test(code)) return waiting
  if (code === 'PLATFORM_ONTOLOGY_PUBLISH_PLAN_FORBIDDEN') return '其他用户发起的发布尚未结束，请联系发起人。'
  if (code === 'PLATFORM_ONTOLOGY_TARGET_ATTRIBUTION_REQUIRED' || code === 'PLATFORM_ONTOLOGY_TARGET_ATTRIBUTION_CONFLICT') {
    return '平台已有同名定义，无法确定归属。请联系管理员确认归属或更换技术名。'
  }
  if (code === 'PLATFORM_ONTOLOGY_EMPTY_DRAFT') return '当前工作稿为空，请先添加本体对象。'
  if (code === 'PLATFORM_ONTOLOGY_OBJECT_GOVERNANCE_UNVERIFIED') return '部分对象的治理字段暂不支持发布到平台，请检查对象定义。'
  const status = issue?.outcome?.details?.httpStatus ?? issue?.status
  if (status === 403 || status === 401 || /FORBIDDEN|ACCESS_DENIED/.test(code) || /无权写入平台正式本体/.test(issue?.message || '')) {
    return '当前账号没有本体发布权限。'
  }
  if (code === 'PLATFORM_ONTOLOGY_PUBLISH_BASIS_CHANGED' || code === 'PLATFORM_ONTOLOGY_BASIS_CHANGED' || progress?.status === 'drift') return '本体或平台定义已变化，请刷新后查看。'
  if (progress?.status === 'failed') return progress.canResume ? '上次发布中断，可再次点击发布继续。' : '上次发布未完成，当前无法继续。'
  if (code === 'PLATFORM_ONTOLOGY_PUBLISH_INVALID_PREVIEW') return '无法确认本体的当前版本，请刷新后重试。'
  if (code.startsWith('PLATFORM_ONTOLOGY_')) {
    const reason = platformOntologyBlockerMessage(issue, '').split(/[；。]/)[0]
    if (reason && !/计划哈希|意图 |版本令牌|[0-9a-f]{32}/i.test(reason)) return reason.slice(0, 100) + '。'
  }
  return '暂时无法发布，请稍后查看状态。'
}

// Both views use this presentation boundary. A failed dispatch may refresh status but can never trigger another write.
export async function runOntologyPublishAction({ publish, read, isCurrent, projectId, ontologyId, previous = null }) {
  const notice = (type, message, progress = null, review = false) => ({ type, message, progress, review })
  function status(preview, error) {
    if (preview && (preview.projectId !== projectId || preview.ontologyId !== ontologyId)) {
      return notice('warning', waiting, null, true)
    }
    const active = preview?.activePublish
    const plan = preview?.publishPlan
    const blockers = Array.isArray(preview?.blockers) ? preview.blockers : []
    const issue = blockers.find(item => item?.code !== 'PLATFORM_ONTOLOGY_PUBLISH_ACTIVE_PLAN') ||
      preview?.blocker || error || blockers[0]
    if (active) {
      const bound = plan?.mode === 'staged' && isHash(plan.hash) && plan.hash === active.planHash &&
        plan.projectId === projectId && plan.ontologyId === ontologyId && active.projectId === projectId &&
        active.ontologyId === ontologyId && active.domainId === plan.domainId && active.ownerId === plan.ownerId
      const progress = bound ? active : null
      if (bound && active.status === 'unknown' && preview.currentRuleMatches === true && preview.zeroWrites === true &&
          preview.basis == null && preview.capability?.available === false && blockers.length === 1 &&
          blockers[0]?.code === 'PLATFORM_ONTOLOGY_PUBLISH_ACTIVE_PLAN') {
        return notice('info', '当前本体已是最新。', progress)
      }
      const resumable = bound && Array.isArray(plan.steps) && canContinuePublish(plan, active) &&
        blockers.length === 1 && blockers[0]?.code === 'PLATFORM_ONTOLOGY_PUBLISH_ACTIVE_PLAN'
      const message = publishIssue(issue, { ...active, canResume: resumable })
      return notice('warning', message, progress, !resumable || message === waiting)
    }
    if (!blockers.length && !preview?.blocker && preview?.zeroWrites && preview?.plan?.kind === 'noop') {
      return notice('info', '当前本体已是最新。')
    }
    if (issue) {
      const message = publishIssue(issue)
      return notice('warning', message, null, !preview || message === waiting || !issue.code)
    }
    if (preview?.zeroWrites && preview?.capability?.available) return notice('info', '当前本体有可发布的变更。')
    return notice('warning', waiting, null, true)
  }
  if (!isCurrent()) return null
  try {
    if (!publish) {
      const preview = await read()
      return isCurrent() ? status(preview) : null
    }
    const outcome = await publish()
    if (!isCurrent()) return null
    if (outcome?.blocked || outcome?.status === 'blocked') return status(outcome.preview, outcome.blocker)
    if (outcome?.status === 'noop' || outcome?.status === 'already_synchronized') return notice('info', '当前本体已是最新。')
    if (outcome?.status === 'stopped') return notice('info', '已停止发布，已生效的定义保持不变。')
    const result = outcome?.result
    if (outcome?.status === 'executed' && result?.verification?.complete === true && result.verification.platformReadback === true &&
        result.planState?.status === 'completed' && (result.attribution?.attributable === true ||
        (result.attribution?.attributable === false && result.attribution.definitionKeys?.length === 0 &&
          outcome.preview?.publishPlan?.steps?.every(step => step.kind.startsWith('delete_'))))) {
      return notice('success', '本体已发布到 OntoPlato。')
    }
    // A partial receipt can only trigger a read. Never replay a write from this click.
    if (outcome?.status === 'partial' || outcome?.status === 'needs_review') {
      let preview
      try { preview = await read() } catch { /* Leave the button in read-only mode. */ }
      if (!isCurrent()) return null
      if (preview?.activePublish || preview?.blockers?.length || preview?.plan?.kind === 'noop') return status(preview)
    }
    return notice('warning', '发布尚未完成，请稍后查看状态。', null, true)
  } catch (error) {
    if (!isCurrent()) return null
    if (error?.code === 'USER_CANCELLED' || error?.outcomeKind === 'cancelled') return previous || notice('info', '已取消发布。')
    if (!publish) return notice('warning', '暂时无法获取发布状态，请稍后再试。', previous?.progress, true)
    if (error?.code === 'PLATFORM_ONTOLOGY_PUBLISH_INVALID_PREVIEW' || error?.code === 'PLATFORM_ONTOLOGY_PUBLISH_BASIS_CHANGED' ||
        error?.code === 'PLATFORM_ONTOLOGY_PUBLISH_FORBIDDEN' || error?.status === 403) return notice('error', publishIssue(error))
    let preview
    try { preview = await read() } catch { /* Keep uncertain writes read-only. */ }
    if (!isCurrent()) return null
    return status(preview, error)
  }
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

function canContinuePublish(plan, progress) {
  if (!plan || !progress || progress.status !== 'failed' || progress.canResume !== true ||
      progress.resumeBlocker || progress.unknownStepIds?.length !== 0 || progress.planHash !== plan.hash ||
      progress.ownerId !== plan.ownerId || progress.domainId !== plan.domainId ||
      progress.ontologyId !== plan.ontologyId || progress.projectId !== plan.projectId ||
      !isCount(progress.completedCount) || progress.totalCount !== plan.steps.length ||
      progress.completedCount >= plan.steps.length || progress.completedStepIds?.length !== progress.completedCount ||
      progress.pendingStepIds?.length !== plan.steps.length - progress.completedCount) return false
  return progress.failedStepId === plan.steps[progress.completedCount].id && plan.steps.every((step, i) =>
    step.id === (i < progress.completedCount ? progress.completedStepIds[i] : progress.pendingStepIds[i - progress.completedCount]))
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
      invalidPreview('恢复发布时，工作稿或平台定义已变化')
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
    // Active plans carry their blockers both on the preview and on the frozen steps.
    const mirroredBlockers = preview.capability.available === false && preview.blockers.length > 0 &&
      plan.blockers.length === preview.blockers.length && plan.blockers.every((item, i) =>
        typeof item?.code === 'string' && item.code && item.code === preview.blockers[i]?.code)
    if (!plan.steps.length || (plan.blockers.length && !mirroredBlockers)) invalidPreview('分步发布计划没有可执行步骤或仍含阻断')
    const seenIds = new Set()
    for (let index = 0; index < plan.steps.length; index += 1) {
      const step = plan.steps[index]
      if (!isRecord(step) || step.index !== index || typeof step.id !== 'string' || !step.id ||
          !STAGE_STEP_KINDS.has(step.kind) || typeof step.operation !== 'string' || !step.operation ||
          typeof step.path !== 'string' || (step.kind === 'append_json_rule'
            ? step.path !== '/admin/setSchema' || step.operation !== 'appendOntologyRule' || plan.steps.length !== 1 ||
              step.destructive || !isHash(step.body?.beforeRule) || !isHash(step.body?.afterRule)
            : !step.path.startsWith('/ontology/model/')) ||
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
    if (!blockedPreview && action === 'resume' && !canContinuePublish(plan, progress)) invalidPreview('当前进度不允许继续执行')
    if (!blockedPreview && action === 'stop' && progress.canStop !== true) invalidPreview('当前进度不允许标记停止')
  }
  return plan
}

function validatePreviewContract(preview, ontologyId, action = 'start', planId) {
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
    // Stop records an interrupted result even if the draft changed after the last verified step.
    // The server supplies the first step as a descriptor in this case; it is never dispatched.
    const descriptorIndex = action === 'stop' && completedCount === preview.publishPlan.steps.length ? 0 : completedCount
    const expectedStep = preview.publishPlan.steps[descriptorIndex]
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
  if (options.projectId !== undefined && preview.projectId !== options.projectId) invalidPreview('项目已切换')
  const stagedPlan = isRecord(preview.publishPlan) ? preview.publishPlan : null
  // A new click may continue an explicitly refused step, but only after a second, plan-bound read.
  // This branch runs before any write and is never entered from the error path.
  if (action === 'start' && preview.activePublish) {
    if (!preview.blockers.length || preview.capability.available !== false || preview.basis != null) {
      invalidPreview('上次发布尚未结束')
    }
    if (preview.blockers.length === 1 && preview.blockers[0]?.code === 'PLATFORM_ONTOLOGY_PUBLISH_ACTIVE_PLAN' &&
        canContinuePublish(stagedPlan, preview.activePublish)) {
      return publishPlatformOntologyThroughBridge(bridge, {
        ...options, projectId: preview.projectId, action: 'resume', planId: stagedPlan.hash,
      })
    }
  }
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
  // Bind the direct action to exactly the preview the person initiated. The server still computes its own basis.
  const writeOptions = stagedPlan && action !== 'stop'
    ? { action, ...previewOptions, expectedBasisDigest: preview.basis.basisDigest }
    : previewOptions
  const result = writeOptions
    ? await bridge.publishPlatformOntology(ontologyId, writeOptions)
    : await bridge.publishPlatformOntology(ontologyId)
  assertCurrentAfterDispatch(isCurrent, ontologyId, result)
  if (!isRecord(result) || typeof result.status !== 'string') {
    throw fixedError(PLATFORM_ONTOLOGY_PUBLISH_EMPTY_RECEIPT, '平台未返回可核验的写入回执，请核对正式本体，不要重复提交。')
  }
  if ((action === 'stop') !== (result.status === 'stopped')) {
    throw fixedError(PLATFORM_ONTOLOGY_PUBLISH_UNVERIFIED, '返回结果与本次发布动作不一致。')
  }
  if (stagedPlan) {
    const state = result.planState
    const wrongScope = result.projectId !== preview.projectId || result.ontologyId !== ontologyId ||
      result.sourceVersion !== preview.sourceVersion || result.planHash !== stagedPlan.hash
    const wrongProgress = result.status !== 'already_synchronized' && (!isRecord(state) ||
      state.planHash !== stagedPlan.hash || state.ownerId !== stagedPlan.ownerId || state.domainId !== stagedPlan.domainId ||
      state.projectId !== preview.projectId || state.ontologyId !== ontologyId || state.totalCount !== stagedPlan.steps.length ||
      !isCount(state.completedCount) || state.completedCount > state.totalCount)
    if (wrongScope || wrongProgress) {
      throw fixedError(PLATFORM_ONTOLOGY_PUBLISH_UNVERIFIED, '返回结果与本次发布的本体或进度不一致。')
    }
    if (result.status === 'stopped' || result.status === 'already_synchronized') {
      const attribution = result.attribution
      if (attribution?.attributable !== false || attribution.basisDigest !== preview.basis.basisDigest ||
          !Array.isArray(attribution.definitionKeys) || attribution.definitionKeys.length) {
        throw fixedError(PLATFORM_ONTOLOGY_PUBLISH_UNVERIFIED, '未写入操作的返回结果与本次发布不一致。')
      }
    }
  }
  if (result.status === 'stopped') {
    const state = result.planState
    const planSteps = stagedPlan?.steps || []
    const knownIds = new Set(planSteps.map(step => step.id))
    const completedIds = Array.isArray(state?.completedStepIds) ? state.completedStepIds : null
    const unknownIds = Array.isArray(state?.unknownStepIds) ? state.unknownStepIds : null
    if (!stagedPlan || result.applied !== false || state.status !== 'stopped' ||
        result.verification?.complete !== false || !completedIds || !unknownIds ||
        state.completedCount !== completedIds.length ||
        completedIds.some((id, index) => id !== planSteps[index]?.id) ||
        unknownIds.some(id => completedIds.includes(id) || !knownIds.has(id))) {
      throw fixedError(PLATFORM_ONTOLOGY_PUBLISH_UNVERIFIED, '平台停止回执与当前计划不一致或把未知步骤计为完成，请刷新核对，不要重复提交。')
    }
    return {
      preview, status: 'stopped', blocked: false, result, activePublish: state,
      message: result.message || '分步发布已停止；已确认完成范围与未知/未完成范围不同，未知步骤不计为完成，平台不会自动继续。',
    }
  }
  if (result.status === 'already_synchronized') {
    if (result.applied !== false || result.verification?.platformReadback !== true || result.verification?.complete !== true ||
        (stagedPlan && result.verification.sourceReadback !== true)) {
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
    const actualAttributionKeys = isRecord(attribution) && Array.isArray(attribution.definitionKeys)
      ? [...attribution.definitionKeys].sort() : null
    if (result.applied !== true || result.verification.sourceReadback !== true ||
        !isRecord(attribution) || attribution.attributable !== (expectedAttributionKeys.length > 0) ||
        !actualAttributionKeys || attribution.basisDigest !== preview.basis.basisDigest ||
        actualAttributionKeys.length !== expectedAttributionKeys.length ||
        actualAttributionKeys.some((key, index) => key !== expectedAttributionKeys[index]) ||
        completedIds.length !== stagedPlan.steps.length ||
        stagedPlan.steps.some((step, index) => completedIds[index] !== step.id) ||
        !Array.isArray(state.unknownStepIds) || state.unknownStepIds.length || state.failedStepId !== null ||
        !Array.isArray(state.pendingStepIds) || state.pendingStepIds.length) {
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

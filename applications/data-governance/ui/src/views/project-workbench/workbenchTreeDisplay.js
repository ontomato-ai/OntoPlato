import { t } from '@/i18n'
export function createWorkbenchTreeDisplay(context = {}) {
  const {
    buildSourceFieldDragPayload,
    ontologyModelJson,
    openRightContextPanel,
    resolveNodeType,
    resolveOntologyDomainColor,
    selectTreeNode,
  } = context

  function resolveTreeSlotNode(node = {}) {
    if (node?.dataRef) return node.dataRef
    if (node?.key) return node
    return node || {}
  }

  function currentOntologyModelJson() {
    return ontologyModelJson && typeof ontologyModelJson === 'object' && 'value' in ontologyModelJson
      ? ontologyModelJson.value
      : ontologyModelJson
  }

  function getTreeNodeType(node = {}) {
    const data = resolveTreeSlotNode(node)
    return data.nodeType || resolveNodeType(data)
  }

  function getTreeNodeTitle(node = {}) {
    const data = resolveTreeSlotNode(node)
    // 用户 2026-10-20：API 数据来源（明道云）的表名/字段名是内部 ID，直接展示成串 ID
    // 不可读。源侧提供了业务名/中文名（tableAlias、字段 display_name）时优先展示它；
    // 技术名保留在副标题与 tooltip 里，`title` 字段本身仍是稳定标识，不动数据契约。
    const type = getTreeNodeType(data)
    if ((type === 'table' || type === 'field') && data.alias && data.alias !== data.title) {
      return String(data.alias).trim() || data.title || ''
    }
    return data.title || ''
  }

  function getTreeNodeAlias(node = {}) {
    const data = resolveTreeSlotNode(node)
    return data.alias || ''
  }

  function getTreeNodeSubtitle(node = {}) {
    const data = resolveTreeSlotNode(node)
    const type = getTreeNodeType(data)
    // 主标题显示业务名时，副标题改为技术名（字段 ID / 工作表 ID），便于对照排障。
    if ((type === 'table' || type === 'field') && data.alias && data.alias !== data.title) {
      return data.title || ''
    }
    return data.subtitle || data.alias || ''
  }

  function getTreeNodeDomainColor(node = {}) {
    const data = resolveTreeSlotNode(node)
    const type = getTreeNodeType(data)
    if (!['ontology-domain', 'ontology-object', 'ontology-attribute'].includes(type)) return ''
    return data.domainColor || resolveOntologyDomainColor(
      data.domainKey || data.payload?.domain_key || data.payload?.domain,
      currentOntologyModelJson()?.domains || [],
    )
  }

  function compactTreeSubtitle(value = '') {
    const text = String(value || '').trim()
    if (!text) return ''
    const normalized = text
      .replace(/\(([^)]{18})[^)]*\)/g, '($1...)')
      .replace(/（([^）]{18})[^）]*）/g, '（$1...）')
      .replace(/(\/[^/\s]{12})[^/\s]*/g, '$1...')
    return normalized.length > 24 ? `${normalized.slice(0, 24)}...` : normalized
  }

  function getTreeNodeMetaText(node = {}) {
    const data = resolveTreeSlotNode(node)
    const type = getTreeNodeType(data)
    if (type === 'datasource') {
      if (data.analysisPending) {
        const detectedSheetCount = Number(data.detectedSheetCount || data.detectedSheetNames?.length || 0)
        return detectedSheetCount > 0
          ? t('待 AI 识别 · {0} 个 Sheet', [detectedSheetCount])
          : t('待 AI 识别')
      }
      const qualityBadge = data.qualityBadge || data.detail?.qualitySummary?.status || ''
      const tableText = t('{0} 张表', [Number(data.tableCount || data.children?.length || 0)])
      return qualityBadge ? `${qualityBadge} · ${tableText}` : t('数据来源 · {0}', [tableText])
    }
    if (type === 'table') return t('{0} 个字段', [Number(data.fieldCount || 0)])
    if (type === 'knowledge-asset') {
      const refCount = Number(data.ontologyReferences?.referenceCount || data.ontologyReferences?.targets?.length || 0)
      return refCount > 0 ? t('引用 {0}', [refCount]) : data.referenceStatus || t('未引用')
    }
    if (type === 'knowledge-group') return data.summary || t('{0} 条', [Number(data.children?.length || 0)])
    if (type === 'analytics-semantic-group') return data.summary || t('{0} 条', [Number(data.children?.length || 0)])
    if (type === 'analytics-semantic-asset') return data.summary || data.kind || ''
    if (type === 'question-group') return data.summary || t('{0} 个', [Number(data.children?.length || 0)])
    if (type === 'business-question') {
      const statusLabels = {
        answerable: t('可回答'),
        partially_answerable: t('部分可答'),
        not_answerable: t('不可答'),
        ambiguous: t('口径不清'),
        not_validated: t('未验证'),
      }
      const status = String(data.validationStatus || data.payload?.validation_status || data.payload?.latestValidation?.validation_status || '').toLowerCase()
      if (statusLabels[status]) return statusLabels[status]
      const score = Number(data.coverageScore ?? data.payload?.coverage_score ?? data.payload?.latestValidation?.coverage_score)
      if (Number.isFinite(score) && score > 0) return t('覆盖 {0}%', [Math.round(score)])
      return ''
    }
    if (type === 'knowledge-scope' || type === 'knowledge-evidence-source') return data.summary || ''
    if (type === 'mapping-rule-object' && data.ruleStats) {
      const stats = data.ruleStats || {}
      const total = Number(stats.total || 0)
      const mapped = Number(stats.mapped ?? stats.configured ?? 0)
      const incomplete = Number(stats.incomplete || 0)
      const unconfigured = Number(stats.unconfigured || 0)
      const parts = [t('覆盖 {0}/{1}', [mapped, total])]
      if (incomplete > 0) parts.push(t('缺 {0}', [incomplete]))
      if (unconfigured > 0) parts.push(t('未 {0}', [unconfigured]))
      return parts.join(' · ')
    }
    if (data.ruleNavigation) return data.ruleStatusShort || ''
    return ''
  }

  function resolveTreeNodeIcon(node = {}) {
    const data = resolveTreeSlotNode(node)
    const nodeType = getTreeNodeType(node)
    if (nodeType === 'datasource') return 'datasource'
    if (nodeType === 'table') return 'table'
    if (nodeType === 'field') return 'field'
    if (nodeType === 'ontology-relation' || nodeType === 'ontology-relation-group') return 'relation'
    if (nodeType === 'ontology-object' || nodeType === 'ontology-domain') return 'object'
    if (nodeType === 'mapping-rule-object') return 'object'
    if (nodeType === 'ontology-attribute' && data.ruleNavigation) return 'rule'
    if (nodeType === 'knowledge-scope') return 'knowledge'
    if (nodeType === 'knowledge-evidence-source') return 'knowledge'
    if (nodeType === 'analytics-semantic-group' || nodeType === 'analytics-semantic-asset') return 'semantic'
    if (nodeType === 'question-group') return 'question'
    if (nodeType === 'business-question') return 'question'
    if (nodeType === 'knowledge-asset') {
      const data = resolveTreeSlotNode(node)
      const assetType = data.knowledgeAssetType || data.payload?.assetType || data.assetType || ''
      if (assetType === 'object') return 'object'
      if (assetType === 'term') return 'knowledge'
      if (assetType === 'rule') return 'rule'
      if (assetType === 'relation') return 'relation'
      if (assetType === 'flow') return 'flow'
      if (assetType === 'question') return 'question'
    }
    return 'knowledge'
  }

  function getTreeNodeIconKey(node = {}) {
    return resolveTreeNodeIcon(node)
  }

  function renderRailIconKey(tab = {}) {
    return tab.iconKey || 'book'
  }

  function isTreeFieldMapped(node = {}) {
    const data = resolveTreeSlotNode(node)
    return getTreeNodeType(data) === 'field' && Number(data.mappingCount || 0) > 0
  }

  /** 字段被**明确忽略**（字段级处置，不参与建模）——与「未映射」是两件事。 */
  function isTreeFieldIgnored(node = {}) {
    const data = resolveTreeSlotNode(node)
    if (getTreeNodeType(data) !== 'field') return false
    if (data.ignored === true) return true
    return String(data.disposition || '').trim().toLowerCase() === 'ignored'
  }

  function getTreeMappingChipTooltip(node = {}) {
    const data = resolveTreeSlotNode(node)
    if (getTreeNodeType(data) !== 'field') return ''
    if (isTreeFieldIgnored(data)) {
      return t('已忽略：该字段被明确标记为不参与建模。点击查看详情。')
    }
    if (isTreeFieldMapped(data)) {
      return data.mappingSummary
        ? t('已映射：{0}。点击查看映射详情。', [data.mappingSummary])
        : t('已映射到本体属性。点击查看映射详情。')
    }
    return t('未映射到本体属性。点击查看待处理问题。')
  }

  function handleTreeMappingChipClick(node, event) {
    event?.stopPropagation?.()
    const data = resolveTreeSlotNode(node)
    if (!data?.key) return
    selectTreeNode(data)
    openRightContextPanel('detail')
  }

  // ── 类型待复核徽标（2026-10-11）──────────────────────────────────────────
  // 数字与清单同源：节点的 pendingReviewCount / pendingReviewColumns / pendingReviewTables
  // 由 workbenchResourceBuilders 在建树时从 `type-readiness` 摘要挂上；
  // 只有 > 0 才显示——0 或"全部 confirmed"的表/数据来源一律不加标记，避免噪声徽标。
  function getTreeTypeReviewCount(node = {}) {
    const data = resolveTreeSlotNode(node)
    const type = getTreeNodeType(data)
    if (type !== 'table' && type !== 'datasource') return 0
    const count = Number(data.pendingReviewCount || 0)
    return Number.isFinite(count) && count > 0 ? count : 0
  }

  function getTreeTypeReviewBadgeLabel(node = {}) {
    const count = getTreeTypeReviewCount(node)
    // 短文案（2026-10-11 用户截图反馈）：「1 列表类型待复核」会被读成表名，改成「类型待复核 1」
    return count > 0 ? t('类型待复核 {0}', [count]) : ''
  }

  function formatTypeReviewColumn(column = {}) {
    const name = String(column?.name || '').trim()
    const displayName = String(column?.displayName || '').trim()
    if (displayName && name) return `${displayName}（${name}）`
    return displayName || name
  }
  function getTreeTypeReviewBadgeTooltip(node = {}) {
    const data = resolveTreeSlotNode(node)
    const count = getTreeTypeReviewCount(data)
    if (!count) return ''
    if (getTreeNodeType(data) === 'table') {
      const columns = Array.isArray(data.pendingReviewColumns) ? data.pendingReviewColumns : []
      const names = columns.slice(0, 12).map(formatTypeReviewColumn).filter(Boolean)
      const more = columns.length > 12 ? t(' 等 {0} 列', [columns.length]) : ''
      const detail = names.length ? t('：{0}{1}', [names.join('、'), more]) : ''
      return t('类型由系统自动裁决；这 {0} 列的依据存在冲突，需要人工复核{1}。点击打开「编辑表信息」逐列查看，想改再改。', [count, detail])
    }
    const tables = Array.isArray(data.pendingReviewTables) ? data.pendingReviewTables : []
    const names = tables.slice(0, 10).map(item => `${item.tableRef || item.tableName}（${item.count}）`)
    const more = tables.length > 10 ? t(' 等 {0} 张表', [tables.length]) : ''
    const detail = names.length ? t('：{0}{1}', [names.join('、'), more]) : ''
    return t('该数据来源有 {0} 列类型待复核（依据存在冲突，需要人工复核）{1}。点击打开「编辑表信息」查看明细。', [count, detail])
  }

  // ── 身份就绪徽标（主键候选，2026-10-11）────────────────────────────────
  // 与「N 列类型待复核」并列：`N 表身份未定`（扫描证明无稳定身份，琥珀）、
  // `N 表主键候选待采用`（扫出候选但还没采用，弱样式）。
  // 关系型数据来源主键来自 DDL —— 建树时 identityBadge 为 null，这里直接不显示。
  // 未做过全量扫描时只能显示「N 表身份未扫描」（数字 = 未声明主键且未扫描的表数），
  // 绝不编造候选数（scan=false 时后端只回传声明主键）。
  function identityTableNames(tables = [], limit = 10) {
    const names = (Array.isArray(tables) ? tables : [])
      .slice(0, limit)
      .map(item => item?.tableRef || item?.tableName)
      .filter(Boolean)
    const more = tables.length > limit ? t(' 等 {0} 张表', [tables.length]) : ''
    return names.length ? t('：{0}{1}', [names.join('、'), more]) : ''
  }

  function getTreeIdentityBadges(node = {}) {
    const data = resolveTreeSlotNode(node)
    const type = getTreeNodeType(data)
    if (type === 'table') {
      const conclusion = String(data.identityConclusion || '')
      if (conclusion === 'candidate_single' || conclusion === 'candidate_composite') {
        return [{
          kind: 'candidate',
          label: t('主键候选待采用'),
          tooltip: t('全量扫描证明该表存在可用主键候选（唯一且非空），尚未采用。点击打开「编辑表信息 → 身份就绪」查看依据并采用。'),
        }]
      }
      if (conclusion === 'no_stable_identity') {
        return [{
          kind: 'no-identity',
          label: t('身份未定'),
          tooltip: t('全量扫描没有找到唯一且非空的单列或组合（该表没有稳定身份），发布/同步时会因缺少身份规则阻断。点击打开「编辑表信息 → 身份就绪」查看依据。'),
        }]
      }
      // 采样型来源（关系型/在线）：平台不落业务行，只能给"样本内唯一"的**提示级**结论
      if (conclusion === 'sampled_source_hint') {
        return [{
          kind: 'candidate-sample',
          label: t('主键建议（样本）'),
          tooltip: t('受控采样里存在非空且唯一的列，可作主键提示；样本唯一不等于全量唯一，发布前请用全量数据确认。点击打开「编辑表信息 → 唯一标识」查看。'),
        }]
      }
      return []
    }
    if (type !== 'datasource') return []
    const badges = []
    const candidateCount = Number(data.identityCandidateCount || 0)
    const noIdentityCount = Number(data.identityNoIdentityCount || 0)
    const unscannedCount = Number(data.identityUnscannedCount || 0)
    if (candidateCount > 0) {
      // 用户 2026-10-14：「像这种，应该是可以直接全部一键采纳，而不是只有一个个地点」——
      // 数据来源行给一颗**动作徽标**（放在最前，免得被"最多 2 条、其余 +N"折叠掉）。
      // 只覆盖**全量扫描证明唯一且非空**的候选；提示级 `sampled_source_hint` 不在这个集合里（不能自动拍板）。
      badges.push({
        kind: 'candidate-bulk-adopt',
        label: t('全部采纳（{0}）', [candidateCount]),
        tooltip: t('把已扫描出主键候选的 {0} 张表**一次全部采用**（全量扫描证明候选唯一且非空）{1}。要逐张看依据再决定，就点旁边的「主键候选 {0}」。', [candidateCount, identityTableNames(data.identityCandidateTables)]),
        action: 'identity-bulk-adopt',
      })
      badges.push({
        kind: 'candidate',
        label: t('主键候选 {0}', [candidateCount]),
        tooltip: t('该数据来源有 {0} 张表已扫描出可用主键候选（唯一且非空），尚未采用{1}。点击打开「编辑表信息 → 身份就绪」采用候选。', [candidateCount, identityTableNames(data.identityCandidateTables)]),
      })
    }
    if (noIdentityCount > 0) {
      badges.push({
        kind: 'no-identity',
        label: t('身份未定 {0}', [noIdentityCount]),
        tooltip: t('该数据来源有 {0} 张表没有稳定身份（无唯一且非空的单列或组合），发布/同步时会因缺少身份规则阻断{1}。点击打开「编辑表信息 → 身份就绪」查看依据。', [noIdentityCount, identityTableNames(data.identityNoIdentityTables)]),
      })
    }
    if (!badges.length && unscannedCount > 0) {
      badges.push({
        kind: 'unscanned',
        label: t('身份未扫描 {0}', [unscannedCount]),
        tooltip: t('该数据来源有 {0} 张表尚未做身份全量扫描（主键决定对象记录的唯一标识，缺失会在发布时硬阻断）{1}。点击打开「编辑表信息 → 身份就绪」点「扫描全量」。', [unscannedCount, identityTableNames(data.identityUnscannedTables)]),
      })
    }
    // 采样型来源（关系型/在线）：只到"样本内唯一"这一级，明确标注（样本），不与全量候选混为一谈
    const sampleHintCount = Number(data.identitySampleHintCount || 0)
    if (!badges.length && sampleHintCount > 0) {
      badges.push({
        kind: 'candidate-sample',
        label: t('主键建议 {0}（样本）', [sampleHintCount]),
        tooltip: t('该数据来源有 {0} 张表在受控采样里存在非空且唯一的列，可作主键提示{1}。样本唯一不等于全量唯一，发布前请用全量数据确认。', [sampleHintCount, identityTableNames(data.identitySampleHintTables)]),
      })
    }
    return badges
  }

  // ── 树行就绪徽标的统一清单（2026-10-11 用户截图反馈）────────────────────
  // 徽标从标题行移到名字下面独立一行，最多显示 2 条、其余折叠成 `+N`（tooltip 列全），
  // 这样默认树宽（约 250–300px）也不会把徽标截断、把标题挤没。
  // 每项：{ key, kind, label, tooltip, action }；action 是点击时要 emit 的事件名。
  function getTreeReadinessBadges(node = {}) {
    const data = resolveTreeSlotNode(node)
    const badges = []
    if (getTreeTypeReviewCount(data) > 0) {
      badges.push({
        key: 'type-review',
        kind: 'type-review',
        label: getTreeTypeReviewBadgeLabel(data),
        tooltip: getTreeTypeReviewBadgeTooltip(data),
        action: 'type-review-click',
      })
    }
    for (const item of getTreeIdentityBadges(data)) {
      badges.push({
        // 徽标可以自带 `action`（如数据来源行的「全部采纳」）；没带就落到「打开编辑表信息」
        key: item.key || `identity-${item.kind}`,
        kind: item.kind,
        label: item.label,
        tooltip: item.tooltip,
        action: item.action || 'identity-review-click',
      })
    }
    return badges
  }

  /** 折叠掉的徽标（超出 limit 的那些），供 `+N` 的 tooltip 列全。 */
  function getTreeReadinessOverflowBadges(node = {}, limit = 2) {
    const badges = getTreeReadinessBadges(node)
    return badges.length > limit ? badges.slice(limit) : []
  }

  function handleTreeNodeDragStart(node, event) {
    const data = resolveTreeSlotNode(node)
    if (data?.nodeType !== 'field') return
    const payload = buildSourceFieldDragPayload(data)
    event.dataTransfer.effectAllowed = 'link'
    event.dataTransfer.setData('application/x-datagov-source-field', JSON.stringify(payload))
    event.dataTransfer.setData('text/plain', `${payload.tableName}.${payload.fieldName}`)
  }

  function handleTreeTitleClick(node, event) {
    if (event?.target?.closest?.('[data-tree-row-action="true"]')) return
    const data = resolveTreeSlotNode(node)
    if (!data?.key) return
    event?.stopPropagation?.()
    selectTreeNode(data)
  }

  return {
    compactTreeSubtitle,
    getTreeMappingChipTooltip,
    getTreeNodeAlias,
    getTreeNodeDomainColor,
    getTreeNodeIconKey,
    getTreeNodeMetaText,
    getTreeNodeSubtitle,
    getTreeNodeTitle,
    getTreeNodeType,
    getTreeTypeReviewBadgeLabel,
    getTreeTypeReviewBadgeTooltip,
    getTreeTypeReviewCount,
    getTreeIdentityBadges,
    getTreeReadinessBadges,
    getTreeReadinessOverflowBadges,
    handleTreeMappingChipClick,
    handleTreeNodeDragStart,
    handleTreeTitleClick,
    isTreeFieldMapped,
    isTreeFieldIgnored,
    renderRailIconKey,
    resolveTreeNodeIcon,
    resolveTreeSlotNode,
  }
}

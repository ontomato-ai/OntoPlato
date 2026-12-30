/**
 * 本体建模「推进方式」建议（纯函数，2026-10-16）。
 *
 * 背景（用户口径）：新会话空态上的「AI 建模」不该是一个固定提示词，而应**按项目当前状态**
 * 给出不同的推进方式；很多人也不知道本体建模可以**分步推进**（先跑通一条链路，再逐步补齐）。
 * 认知前提：本体模型没有唯一正确答案 —— 能说清业务、覆盖全部数据来源、支撑发布就是 OK 的。
 *
 * 这里只做"状态 → 选项 + 推荐"的纯计算，便于单测；UI 只负责渲染与把提示词填进输入框。
 */

/** 归一化外部状态（都允许缺省，缺省按"未知/没有"处理，绝不抛错）。 */
export function normalizeOntologyAdvanceState(input = {}) {
  const versionLabel = String(input.versionLabel || '').trim()
  const objectCount = Number(input.objectCount || 0)
  return {
    hasOntology: Boolean(versionLabel) || objectCount > 0,
    versionLabel,
    objectCount: Number.isFinite(objectCount) ? objectCount : 0,
    blockingCount: Math.max(0, Number(input.blockingCount || 0) || 0),
    canPublish: input.canPublish !== false,
    rolledBack: Boolean(input.rolledBack),
    datasourceCount: Math.max(0, Number(input.datasourceCount || 0) || 0),
    knowledgeCount: Math.max(0, Number(input.knowledgeCount || 0) || 0),
  }
}

/** 规模门：数据来源多到这个数以上，建议按主题分步，而不是一次铺完。 */
export const LARGE_PROJECT_DATASOURCE_THRESHOLD = 10

/**
 * 按状态给出推进方式（推荐项排第一，并标 recommended=true）。
 * 每条含：label（按钮/标题）、when（一句话"什么时候用"）、prompt（填进输入框的提示词）。
 */
export function buildOntologyAdvanceOptions(input = {}) {
  const state = normalizeOntologyAdvanceState(input)
  const { hasOntology, blockingCount, canPublish, rolledBack, datasourceCount, knowledgeCount } = state
  const options = []
  const push = (key, label, when, prompt, recommended = false) => {
    options.push({ key, label, when, prompt, recommended })
  }

  // ① 刚回退过：先把"回退后的差异"补齐，否则用户会以为回退没生效
  if (rolledBack) {
    push(
      'confirm_rollback',
      '核对回退结果并补齐',
      '刚回退过本体模型，需要知道回退后还缺什么',
      '我刚把本体模型回退到历史版本。请核对该版本与当前业务、数据来源之间的差异，列出需要重新补齐的对象/属性/关系，并给出补齐顺序。',
      true,
    )
  }

  // ② 有阻断问题：先修问题，再谈推进（发布检查是唯一的下游门禁）
  if (blockingCount > 0) {
    push(
      'fix_blockers',
      `先修发布检查的 ${blockingCount} 个阻断项`,
      '发布检查有阻断，发布不了',
      `请先处理当前项目发布检查里的 ${blockingCount} 个阻断问题：逐条说明原因与修法，按影响面排序，改完再复核一次发布检查。`,
      !rolledBack,
    )
  }

  // ③ 还没有本体：从数据来源起第一版，或先梳理业务（看项目手里有什么）
  if (!hasOntology) {
    if (datasourceCount > 0) {
      push(
        'first_version',
        '从数据来源生成第一版',
        '已有数据来源，想尽快看到对象与关系',
        '请读取当前项目的数据来源 Schema 与受控样本，生成第一版本体模型（对象、属性、关系），并说明覆盖了哪些表、哪些字段还没覆盖。',
        blockingCount === 0,
      )
    }
    push(
      'business_interview',
      '先梳理业务再建模',
      '业务口径还不清楚，或数据来源还没接',
      '请以访谈方式先帮我梳理业务：逐步问清业务对象、流程、规则与口径，再据此设计本体模型。',
      datasourceCount === 0 && knowledgeCount === 0,
    )
  } else {
    // ④ 已有本体：按"能不能发布 + 规模"选推进方式
    push(
      'incremental',
      '增量完善现有本体',
      '本体已可用，只想补缺口',
      '请在现有本体模型上做增量完善：结合当前知识资产与数据来源，补齐未覆盖的字段与缺失的关系，并说明本次改了什么。',
      false,
    )
    push(
      'unmapped',
      '补齐未映射的源字段',
      '映射率没到 100%',
      '请列出当前项目里还没有映射到本体属性的源字段，按影响面排序，并给出逐条补齐的方案。',
      false,
    )
    if (datasourceCount >= LARGE_PROJECT_DATASOURCE_THRESHOLD) {
      push(
        'incremental_by_theme',
        '分主题分步推进',
        `数据来源较多（${datasourceCount} 个），一次做完容易失控`,
        '请按主题分步推进本体建模：先选一个业务主题（或一条端到端链路）把对象、属性、映射打通并做发布检查，再逐步覆盖其它主题；每一步告诉我当前进度与下一步。',
        canPublish && blockingCount === 0,
      )
    } else {
      push(
        'incremental_by_theme',
        '分步推进（先跑通一条链路）',
        '想先小范围验证，再逐步铺开',
        '请分步推进本体建模：先选一条最有价值的链路（一个主题或几张核心表）把对象、属性、映射打通并做发布检查，再逐步覆盖其它数据来源；每一步告诉我当前进度与下一步。',
        false,
      )
    }
  }

  // ⑤ 通用：发布检查结论（任何状态都可能想看）
  push(
    'publish_check',
    '做一次发布检查',
    '想知道现在能不能发布、还差什么',
    '请对当前本体模型做一次发布检查：分别列出阻断项与非阻断项，给出"能否发布"的结论和下一步动作。',
    hasOntology && blockingCount === 0 && canPublish && !rolledBack && options.length === 0,
  )

  // 去重 + 推荐项置顶（推荐项只保留第一个）
  const seen = new Set()
  const unique = options.filter((item) => {
    if (seen.has(item.key)) return false
    seen.add(item.key)
    return true
  })
  const recommendedIndex = unique.findIndex((item) => item.recommended)
  if (recommendedIndex > 0) {
    const [picked] = unique.splice(recommendedIndex, 1)
    unique.unshift(picked)
  }
  if (recommendedIndex === -1 && unique.length) unique[0].recommended = true
  return unique
}

/** 推荐项的 key（空态上那行"当前建议"用它）。 */
export function pickRecommendedAdvanceKey(input = {}) {
  const options = buildOntologyAdvanceOptions(input)
  const recommended = options.find((item) => item.recommended) || options[0]
  return recommended ? recommended.key : ''
}

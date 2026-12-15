/**
 * 「建模路线」在待裁决托盘里的分组数据（从 `WorkbenchManualModelingCanvas.vue` 拆出来，2026-10-10）。
 *
 * 纯函数：输入 = prescan 扫描结果 + 画布上的表 + 骨架/外圈候选 + i18n 文案函数，输出 = 5 个可渲染的分组。
 * 拆出来的理由同 `manualCanvasPrecheckReport.js`：画布组件太大，且这段逻辑输入输出确定、值得写测试。
 *
 * 口径（用户 2026-10-10 六/九次反馈）：
 *  - 每条候选都要给**中文名**（`table_comment`）+ 技术名 + 字段数 + 理由；
 *    拿不到注释就**如实**显示「（无表注释）」，不退回技术名（那正是"用户没法从业务上判断"的根因）；
 *  - 「判断歧义表」这一步**按 `needs[].judgment` 聚合**（列 12 行表名不可裁决），逐张清单留给展开区；
 *  - 每组的"一键主按钮"就是这一步的处理动作。
 */
import { t as i18nT } from '@/i18n'


/**
 * `needs[].judgment` → 人话标签。
 * ⚠️ 键必须与后端 `modeling_prescan.py` 的常量**逐字一致**（不是简写）：
 *   split_wide_table / merge_cluster / identity_rule / embed_code_table /
 *   text_structuring / relationship_semantics / semantic_backfill / confirm_exclusion
 * （第一版我按简写 identity/split/text 写，结果全部落到"其它判断"，实测发现。）
 */
export const NEED_JUDGMENT_LABELS = {
  identity_rule: i18nT('主键/身份没定'),
  semantic_backfill: i18nT('字段语义缺失'),
  split_wide_table: i18nT('列数过多，可能要拆对象'),
  text_structuring: i18nT('长文本列要逐列裁决'),
  merge_cluster: i18nT('字段重叠，可能要合并'),
  embed_code_table: i18nT('疑似码表，内嵌还是独立'),
  relationship_semantics: i18nT('缺外键依据的关系'),
  confirm_exclusion: i18nT('命中排除候选判据'),
}

const MAX_ITEMS = 12

/** 按 `datasource_id:table_name` 建 prescan 索引（画布的 `canvasTables` 不带表注释，只能靠它取中文名）。 */
export function buildRouteTableIndex(routeScan) {
  const map = new Map()
  for (const plan of routeScan?.table_plans || []) {
    const key = `${Number(plan.datasource_id || 0)}:${String(plan.table_name || '')}`
    if (key !== '0:') map.set(key, plan)
  }
  return map
}

/** 表的中文名 / 技术名+字段数（`t` 传 i18n 的 t 函数）。 */
export function routeTableMeta(tableIndex, datasourceId, tableName, t) {
  const plan = tableIndex?.get?.(`${Number(datasourceId || 0)}:${String(tableName || '')}`) || null
  const zh = String(plan?.table_comment || '').trim()
  const columns = Number(plan?.column_count || 0)
  return {
    zh,
    title: zh || t('（无表注释）'),
    meta: [String(tableName || ''), columns ? t('{0} 字段', [columns]) : ''].filter(Boolean).join(' · '),
  }
}

/** 「为什么在这一步」：排除候选看 `exclude_reasons`，需判断看 `needs[].why`（去重，见下）。 */
export function routeTableReason(plan, fallback = '') {
  const reasons = [
    ...(plan?.exclude_reasons || []).map(item => item?.message),
    ...(plan?.needs || []).map(item => item?.why),
  ].map(text => String(text || '').trim()).filter(Boolean)
  // `needs` 里那条 exclusion 会把 `exclude_reasons` 原样再拼一遍（实测第 1 步会重复两遍同一句）
  const unique = reasons.filter((text, index) => !reasons.some((other, otherIndex) => otherIndex !== index && other.includes(text)))
  return unique.length ? unique.slice(0, 2).join('；') : fallback
}

/**
 * 构建托盘的 5 个路线分组。
 * @param {object} input
 * @param {Array}  input.steps       `routeSteps`（有 title/countText/foot/done）
 * @param {object} input.groups      `{ exclude, mechanical, needsAi }`（prescan 的 table_plans 分组）
 * @param {Map}    input.tableIndex  `buildRouteTableIndex` 的结果
 * @param {Array}  input.skeletonCandidates
 * @param {Array}  input.ringCandidates
 * @param {Array}  input.skeleton    已钉住的骨架 key 列表
 * @param {Function} input.t         i18n 文案函数
 * @param {object} input.actions     `{ focusTable, pinSkeleton, unpinSkeleton }`
 * @param {object} input.primary     每个分组的一键主按钮：`{ exclude, mechanical, needsAi, skeleton, ring }`
 */
export function buildRouteTrayGroups({
  steps = [],
  groups = {},
  tableIndex = new Map(),
  skeletonCandidates = [],
  ringCandidates = [],
  skeleton = [],
  t,
  actions = {},
  primary = {},
} = {}) {
  const { focusTable = () => {}, pinSkeleton = () => {}, unpinSkeleton = () => {} } = actions
  const stepOf = (key) => steps.find(step => step.key === key) || { title: '', foot: '', countText: '' }
  const indexOf = (key) => Math.max(0, steps.findIndex(step => step.key === key))
  const groupTitle = (key) => t('第 {0} 步 · {1}', [indexOf(key) + 1, stepOf(key).title])

  const buildTableGroup = (key, plans, { emptyText, fallbackReason, aggregate = false }) => {
    const items = (plans || []).slice(0, MAX_ITEMS).map((plan) => {
      const datasourceId = Number(plan.datasource_id || plan.datasourceId || 0)
      const tableName = String(plan.table_name || plan.tableName || '')
      const info = routeTableMeta(tableIndex, datasourceId, tableName, t)
      return {
        key: `route:${key}:${datasourceId}:${tableName}`,
        title: info.title,
        meta: info.meta,
        reason: routeTableReason(plan, fallbackReason),
        actions: [{ label: t('定位'), run: () => focusTable(datasourceId, tableName, info.zh || tableName) }],
      }
    })
    let sections = []
    if (aggregate) {
      const map = new Map()
      for (const plan of plans || []) {
        const datasourceId = Number(plan.datasource_id || plan.datasourceId || 0)
        const tableName = String(plan.table_name || plan.tableName || '')
        const info = routeTableMeta(tableIndex, datasourceId, tableName, t)
        const needs = (plan.needs || []).length ? plan.needs : [{ judgment: 'other', why: fallbackReason }]
        for (const need of needs) {
          const judgment = String(need?.judgment || 'other')
          const bucket = map.get(judgment) || { key: judgment, label: t(NEED_JUDGMENT_LABELS[judgment] || i18nT('其它判断')), why: '', tables: [] }
          if (info.zh || tableName) bucket.tables.push(info.zh || tableName)
          if (!bucket.why && need?.why) bucket.why = String(need.why)
          map.set(judgment, bucket)
        }
      }
      sections = [...map.values()].sort((a, b) => b.tables.length - a.tables.length).map(section => ({
        key: `need:${section.key}`,
        label: t('{0}（{1} 张）', [section.label, section.tables.length]),
        detail: section.why,
        tables: section.tables.slice(0, 6),
        more: Math.max(0, section.tables.length - 6),
      }))
    }
    return {
      key: `route:${key}`,
      stepKey: key,
      index: indexOf(key),
      title: groupTitle(key),
      countText: stepOf(key).countText,
      total: (plans || []).length,
      moreCount: Math.max(0, (plans || []).length - items.length),
      note: stepOf(key).foot,
      emptyText,
      items,
      sections,
      primary: primary[key] || null,
    }
  }

  const list = [
    buildTableGroup('exclude', groups.exclude, {
      emptyText: t('没有明显该排除的表'),
      fallbackReason: t('这类表通常没主键、没注释、像日志/备份；排除只是提案，随时可以在表上右键改回来。'),
    }),
    buildTableGroup('mechanical', groups.mechanical, {
      emptyText: t('这批表都不符合直映条件'),
      fallbackReason: t('字段可以直接变成属性，不必让模型去"想"；建成后还能改名/归域。'),
    }),
    buildTableGroup('needsAi', groups.needsAi, {
      emptyText: t('没有需要额外判断的表'),
      fallbackReason: t('需要判断的对象/关系/语义，AI 可以一次给方案，也可以逐个问。'),
      aggregate: true,
    }),
  ]

  // 第 4 步：骨架提名（同样补中文名；每条可"钉成骨架/取消钉住"）
  list.push({
    key: 'route:skeleton',
    stepKey: 'skeleton',
    index: indexOf('skeleton'),
    title: groupTitle('skeleton'),
    countText: stepOf('skeleton').countText,
    total: skeletonCandidates.length,
    moreCount: Math.max(0, skeletonCandidates.length - MAX_ITEMS),
    note: stepOf('skeleton').foot,
    emptyText: t('还没有能提名的核心对象（先跑扫描）'),
    sections: [],
    primary: primary.skeleton || null,
    items: skeletonCandidates.slice(0, MAX_ITEMS).map((item) => {
      const info = routeTableMeta(tableIndex, item.datasourceId, item.tableName, t)
      const plan = tableIndex?.get?.(`${Number(item.datasourceId || 0)}:${String(item.tableName || '')}`) || null
      const pinned = skeleton.includes(item.key)
      return {
        key: `route:skeleton:${item.key}`,
        title: info.zh || item.title || info.title,
        meta: info.meta || item.title,
        reason: (item.reasons || []).join('；') || routeTableReason(plan, ''),
        actions: [
          {
            label: pinned ? t('取消钉住') : t('钉成骨架'),
            on: pinned,
            run: () => (pinned ? unpinSkeleton(item.key) : pinSkeleton(item.key)),
          },
          { label: t('定位'), run: () => focusTable(item.datasourceId, item.tableName, info.zh || item.title) },
        ],
      }
    }),
  })

  // 第 5 步：外圈候选
  list.push({
    key: 'route:ring',
    stepKey: 'ring',
    index: indexOf('ring'),
    title: groupTitle('ring'),
    countText: stepOf('ring').countText,
    total: ringCandidates.length,
    moreCount: Math.max(0, ringCandidates.length - MAX_ITEMS),
    note: stepOf('ring').foot,
    emptyText: skeleton.length
      ? t('这一圈没有明显的外围表了（剩下的要靠关系探测）')
      : t('先在第 4 步钉住骨架，这里才会算"这一圈该纳谁"'),
    sections: [],
    primary: primary.ring || null,
    items: ringCandidates.slice(0, MAX_ITEMS).map((item) => {
      const parts = String(item.key || '').split(':')
      const datasourceId = Number(parts[1] || 0)
      const tableName = parts.slice(2).join(':')
      const info = routeTableMeta(tableIndex, datasourceId, tableName, t)
      const plan = tableIndex?.get?.(`${datasourceId}:${tableName}`) || null
      return {
        key: `route:ring:${item.key}`,
        title: info.zh || item.title || info.title,
        meta: info.meta || item.title,
        reason: (item.links || []).slice(0, 3).join('、') || routeTableReason(plan, ''),
        actions: [{ label: t('定位'), run: () => focusTable(datasourceId, tableName, info.zh || item.title) }],
      }
    }),
  })
  return list
}

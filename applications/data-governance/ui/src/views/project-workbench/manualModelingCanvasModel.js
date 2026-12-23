/**
 * 手动建模画布的纯逻辑（唯一实现，便于单测与复用）：
 *   - 左侧**嵌套气泡世界**布局（数据来源气泡 → 表气泡 → 字段小气泡，层层聚合、语义缩放）
 *   - 框选命中（世界坐标下的 AABB；数据来源/表在任何缩放档都可选，字段只在字段档可选）
 *   - 选中项 → 叶子字段（拖拽要落到桶里的是字段，不是「表」这个抽象）
 *   - AI 建议索引（表/字段徽章 + 快捷选择分组）
 *
 * 组件只负责画与事件；凡是能算的都算在这里，别把几何和裁决散到模板里。
 */
import { t } from '@/i18n'
// 右画布「域 → 对象」的排布复用关系图谱画布那套 dagre 分层布局（用户 2026-10-09 拍板方案 A：
// 保留圆，只换排布算法；拖拽落点/框选/缩略图/取景都还按圆心+半径走）。
// 注意写全 `.js`：node:test 直接跑这个模块时不做扩展名补全（Vite 两边都认）。
import { layoutOntologyCircles } from './ontologyCircleLayout.js'


/** 稳定哈希：用表名字符串生成确定性的抖动，避免每次打开布局都在跳。 */
export function hashString(value = '') {
  let hash = 2166136261
  const text = String(value || '')
  for (let index = 0; index < text.length; index += 1) {
    hash ^= text.charCodeAt(index)
    hash = Math.imul(hash, 16777619)
  }
  return (hash >>> 0) / 4294967295
}

/** 画布一次渲染的表上限：再多就不是「看着拖」而是「找不着」了，工具栏会提示收窄数据来源。 */
export const MAX_CANVAS_TABLES = 160

// ── 气泡几何（纯圆星云版，用户 2026-09-30）────────────────────────────────
// 字段 = 圆角矩形小气泡；表 = 纯圆（里面装字段小气泡）；数据来源 = 更大的纯圆（里面装表的圆）。
export const FIELD_PILL_HEIGHT = 22
export const FIELD_PILL_GAP = 6
export const FIELD_MIN_PILL_WIDTH = 58
// 上限放到 168：中文标签（如「客户编码(CUS+年月+序号)」）原本被截断成「客户编…」
export const FIELD_MAX_PILL_WIDTH = 168
export const TABLE_PADDING = 5
export const TABLE_MIN_RADIUS = 44
export const TABLE_CIRCLE_GAP = 16
export const DATASOURCE_PADDING = 20
export const DATASOURCE_MIN_RADIUS = 96
export const DATASOURCE_CIRCLE_GAP = 70
/** 收起态对象圆的半径：要装下"对象名 + 一行徽标"（用户 2026-10-09 收起＝实心圆 + 徽标） */
export const COLLAPSED_OBJECT_RADIUS = 56

/**
 * 对象圆顶部留给「名字」的高度带（世界像素）：两行 = 中文名 + 英文技术名。
 *
 * ⚠️ 它是**渲染模式相关**的（用户 2026-10-13 反馈："右侧画布对象展开后顶部有很大空隙"）：
 *   · DOM 星云（默认渲染）：名字画**圆内**（`.mmc-object-name` top:4 + `.mmc-object-meta-line` top:27）
 *     ⇒ 必须留满 44，不然第一排属性胶囊会压到名字上；
 *   · 图谱渲染器（cytoscape）：名字画在**圆上方**（`labelValign: 'top'`，见 `draftGraphData`）
 *     ⇒ 圆内不需要这条带；留了就是纯空档（实测顶部空隙 39px，而底部只有 28px，看着"上重下轻"）。
 * 两个值都从这里出，避免"图谱复制一份布局参数"再次漂移。
 */
export const OBJECT_TITLE_BAND_DOM = 44
export const OBJECT_TITLE_BAND_GRAPH = 0

/** 语义缩放三档：只看数据来源 / 看到表 / 看到字段。
 *  （2026-09-30 起默认**不分层**——所有表所有字段一起铺成星云；保留这个函数是给
 *   「按层级裁剪框选候选」这类可选能力用的，组件不再按它隐藏内容。） */
export const DETAIL_LEVEL_DATASOURCE = 'datasource'
export const DETAIL_LEVEL_TABLE = 'table'
export const DETAIL_LEVEL_FIELD = 'field'

export function bubbleDetailLevel(zoom = 1) {
  if (zoom < 0.5) return DETAIL_LEVEL_DATASOURCE
  if (zoom < 0.82) return DETAIL_LEVEL_TABLE
  return DETAIL_LEVEL_FIELD
}

/**
 * 圆内摆放：把子圆按黄金角螺旋塞进容器（d3.pack 的确定性简化版——不用随机、可单测）。
 * 同半径的按 key 排序保证结果稳定；极端情况下（找不到空位）也会落位，不会死循环。
 */
/** 圆的增量松弛：**只把重叠/过近的圆推开**，不动其它圆的相对位置。
 *
 *  用户二十九次反馈：「在某个对象展开后，应该动态调整和其他对象的距离等，而不是乱糟糟的……
 *  而且要尽量保持展开前的相对位置，而不是展开后又乱放」。
 *  所以布局分两步走：**初次**（或显式"重排"）才跑 `packCircles` 那种全局摆放；
 *  之后任何**尺寸变化**（展开/收起一个对象、属性增删）都只调这个函数——位置来自上一版，谁都不许乱跳。
 *
 *  @param nodes  就地修改：`[{ key, x, y, r }]`
 *  @param lockedKeys 锁住的圆（用户手动摆过的、或刚被展开的那颗）：只推别人，自己不动
 *  @param minGap 圆与圆之间至少要留的间隙
 *  @param push   每次迭代推掉重叠量的比例（小一点＝更柔和、不会突然跳）
 */
export function relaxCircleOverlaps(nodes = [], {
  minGap = 18,
  iterations = 24,
  push = 0.34,
  lockedKeys = [],
} = {}) {
  const locked = new Set((lockedKeys || []).map(String))
  const list = (nodes || []).filter(item => item && Number.isFinite(Number(item.x)) && Number.isFinite(Number(item.y)))
  for (let iteration = 0; iteration < iterations; iteration += 1) {
    let moved = false
    for (let i = 0; i < list.length; i += 1) {
      for (let j = i + 1; j < list.length; j += 1) {
        const a = list[i]
        const b = list[j]
        const need = Number(a.r || 0) + Number(b.r || 0) + minGap
        let dx = Number(b.x) - Number(a.x)
        let dy = Number(b.y) - Number(a.y)
        let distance = Math.hypot(dx, dy)
        if (distance >= need) continue
        if (distance < 0.001) {
          // 完全重合：按索引给一个确定的方向，避免除零与抖动
          const angle = (i * 2.399963) + (j * 0.7)
          dx = Math.cos(angle)
          dy = Math.sin(angle)
          distance = 1
        }
        const overlap = (need - distance) * push
        const ux = dx / distance
        const uy = dy / distance
        const aLocked = locked.has(String(a.key))
        const bLocked = locked.has(String(b.key))
        const shareA = aLocked ? 0 : (bLocked ? 1 : 0.5)
        const shareB = 1 - shareA
        if (shareA) { a.x -= ux * overlap * shareA; a.y -= uy * overlap * shareA }
        if (shareB) { b.x += ux * overlap * shareB; b.y += uy * overlap * shareB }
        moved = true
      }
    }
    if (!moved) break
  }
  return nodes
}

/**
 * 「保位置」：把上一版布局的坐标搬到新一版上（按 `key` 对齐），再只解重叠。
 *
 * 展开一个对象时它的半径会从 ~44 变成 ~250，如果不做这件事，整片星云会重新打包 ⇒ 用户眼里"全乱了"。
 * 这里只做两件事：**同一个 key 沿用旧坐标**；新旧都有的圆之间只推开重叠的部分。
 *
 * @param previous 上一版 `[{ key, x, y, r }]`
 * @param next     新一版 `[{ key, x, y, r }]`（尺寸是新的；坐标只作为"没有历史位置时"的兜底）
 * @returns next 的浅拷贝数组（坐标已就地更新，便于调用方直接写回）
 */
export function carryOverCirclePositions(previous = [], next = [], options = {}) {
  const {
    minGap = 18,
    iterations = 24,
    push = 0.34,
    lockedKeys = [],
  } = options
  const prevByKey = new Map()
  for (const item of previous || []) {
    if (item && item.key !== undefined && Number.isFinite(Number(item.x)) && Number.isFinite(Number(item.y))) {
      prevByKey.set(String(item.key), item)
    }
  }
  const carried = (next || []).map(item => {
    const prev = prevByKey.get(String(item?.key))
    if (!prev) return { ...item }
    return { ...item, x: Number(prev.x), y: Number(prev.y) }
  })
  relaxCircleOverlaps(carried, { minGap, iterations, push, lockedKeys })
  return carried
}

/**
 * 表气泡上的「就绪徽标」——**与数据来源侧栏同一份事实、同一套文案**（用户三十七次反馈：两侧信息要同源归一）。
 *
 * 事实来源（树节点已经带上、画布这边只是透传）：
 *   · `pendingReviewCount`        —— 类型待复核列数（后端 type-readiness）
 *   · `identityUnscannedCount`    —— 身份未扫描表数
 *   · `identityNoIdentityCount`   —— 扫描证明没有稳定身份
 *   · `identityCandidateCount`    —— 有可用主键候选但还没采用
 *   · `mappedFieldCount` / `unmappedFieldCount` —— 字段映射覆盖
 * 口径：**只在 > 0 / 未全覆盖时出现**，不刷存在感（和侧栏一致："0 或全 confirmed 一律不加标记"）。
 *
 * @param table 画布表（`canvasTables` 里的一项）
 * @param t     i18n 函数
 * @returns `[{ key, label, tone, title }]`，tone ∈ warn | bad | info | muted | good
 */
export function tableReadinessBadges(table = {}, t = value => value) {
  const badges = []
  const pending = Number(table.pendingReviewCount || 0)
  if (pending > 0) {
    badges.push({
      key: 'type-review',
      label: t('类型待复核 {0}', [pending]),
      tone: 'warn',
      title: t('有 {0} 列的字段类型还没确认。到右侧「数据来源」面板该表的「编辑表信息 → 类型」里确认。', [pending]),
    })
  }
  const noIdentity = Number(table.identityNoIdentityCount || 0)
  const candidate = Number(table.identityCandidateCount || 0)
  const unscanned = Number(table.identityUnscannedCount || 0)
  if (noIdentity > 0) {
    badges.push({
      key: 'identity-none',
      label: t('身份未定 {0}', [noIdentity]),
      tone: 'bad',
      title: t('全量扫描没有找到唯一且非空的单列/组合（这张表没有稳定身份），发布与同步会因缺少身份规则阻断。到「数据来源」面板该表的「编辑表信息 → 身份就绪」处理。'),
    })
  } else if (candidate > 0) {
    badges.push({
      key: 'identity-candidate',
      label: t('主键候选 {0}', [candidate]),
      tone: 'info',
      title: t('扫描证明存在可用主键候选（唯一且非空），尚未采用。到「数据来源」面板该表的「编辑表信息 → 身份就绪」查看依据并采用。'),
    })
  } else if (unscanned > 0) {
    badges.push({
      key: 'identity-unscanned',
      label: t('身份未扫描 {0}', [unscanned]),
      tone: 'muted',
      title: t('还没做过全量身份扫描：先跑一次扫描，才能判断这张表有没有可用主键。到「数据来源」面板该表的「编辑表信息 → 身份就绪」触发。'),
    })
  }
  // 映射覆盖：**只在拿到与「数据来源」侧栏同一串 `mappingMeta`（预格式化 "N/M"）时才显示**。
  // ⚠️ 曾经按字段的 `mappingCount` 现算，结果是 "0/17"，而侧栏同一张表显示 "16/17" ⇒ **两处数字互相矛盾**，
  // 比不显示更糟（用户三十七次反馈"两侧信息要同源"）。所以这里要求同源字符串，拿不到就不显示。
  const meta = /^(\d+)\s*\/\s*(\d+)$/.exec(String(table.mappingMeta || '').trim())
  const mapped = meta ? Number(meta[1]) : 0
  const total = meta ? Number(meta[2]) : 0
  if (total > 0) {
    badges.push({
      key: 'mapping',
      label: t('映射 {0}/{1}', [mapped, total]),
      tone: mapped === total ? 'good' : 'warn',
      title: mapped === total
        ? t('{0} 个字段都已映射', [total])
        : t('{0} / {1} 个字段已映射，还有 {2} 个没映射', [mapped, total, total - mapped]),
    })
  }
  return badges
}

/** 左画布（DOM 星云）的「保位置」：把上一版世界里的**表**位置搬到新一版上，只解重叠。
 *
 *  为什么要它：`buildBubbleWorld` 是**从头打包**的（`packCircles`），只要有一张表展开/收起、
 *  字段增删导致尺寸变化，整片星云就会重排 ⇒ 用户眼里"展开后又乱放"。
 *  这里只做两件事：同 key 的表沿用旧坐标（字段跟着表平移）；表与表之间只推开重叠的部分。
 *  数据来源不画大圈了，它的 cx/cy 按**自己的表的重心**重算（来源标签就会跟着表走）。
 */
export function carryOverBubbleWorldPositions(previousWorld, nextWorld, { minGap = 20, iterations = 24 } = {}) {
  if (!previousWorld || !nextWorld) return nextWorld
  const prevByKey = new Map()
  for (const source of previousWorld.datasources || []) {
    for (const table of source.tables || []) {
      if (table?.key !== undefined && Number.isFinite(Number(table.cx)) && Number.isFinite(Number(table.cy))) {
        prevByKey.set(String(table.key), { cx: Number(table.cx), cy: Number(table.cy) })
      }
    }
  }
  // 先把所有表按 key 搬到旧位置（搬不动的保持新布局给的位置），并记下平移量好让字段跟上
  const flat = []
  for (const source of nextWorld.datasources || []) {
    for (const table of source.tables || []) {
      const prev = prevByKey.get(String(table.key))
      const dx = prev ? prev.cx - Number(table.cx || 0) : 0
      const dy = prev ? prev.cy - Number(table.cy || 0) : 0
      table.cx = prev ? prev.cx : Number(table.cx || 0)
      table.cy = prev ? prev.cy : Number(table.cy || 0)
      if (dx || dy) {
        table.fields = (table.fields || []).map(field => ({ ...field, x: Number(field.x || 0) + dx, y: Number(field.y || 0) + dy }))
      }
      flat.push({ key: table.key, x: table.cx, y: table.cy, r: Number(table.radius || 60), ref: table })
    }
  }
  relaxCircleOverlaps(flat, { minGap, iterations })
  // 把松弛后的中心写回表、字段跟着再平移一次
  for (const item of flat) {
    const table = item.ref
    const dx = item.x - Number(table.cx)
    const dy = item.y - Number(table.cy)
    if (!dx && !dy) continue
    table.cx = item.x
    table.cy = item.y
    table.fields = (table.fields || []).map(field => ({ ...field, x: Number(field.x || 0) + dx, y: Number(field.y || 0) + dy }))
  }
  // 数据来源气泡：位置 = 它自己那些表的重心（不画大圈了，只用来源标签/包围盒）
  const bounds = { minX: Infinity, minY: Infinity, maxX: -Infinity, maxY: -Infinity }
  for (const source of nextWorld.datasources || []) {
    const tables = source.tables || []
    if (tables.length) {
      source.cx = Math.round(tables.reduce((sum, table) => sum + Number(table.cx || 0), 0) / tables.length)
      source.cy = Math.round(tables.reduce((sum, table) => sum + Number(table.cy || 0), 0) / tables.length)
    }
    bounds.minX = Math.min(bounds.minX, source.cx - Number(source.radius || 0))
    bounds.minY = Math.min(bounds.minY, source.cy - Number(source.radius || 0))
    bounds.maxX = Math.max(bounds.maxX, source.cx + Number(source.radius || 0))
    bounds.maxY = Math.max(bounds.maxY, source.cy + Number(source.radius || 0))
    for (const table of tables) {
      bounds.minX = Math.min(bounds.minX, Number(table.cx) - Number(table.radius || 0))
      bounds.minY = Math.min(bounds.minY, Number(table.cy) - Number(table.radius || 0))
      bounds.maxX = Math.max(bounds.maxX, Number(table.cx) + Number(table.radius || 0))
      bounds.maxY = Math.max(bounds.maxY, Number(table.cy) + Number(table.radius || 0))
    }
  }
  if (!Number.isFinite(bounds.minX)) { bounds.minX = 0; bounds.minY = 0; bounds.maxX = 0; bounds.maxY = 0 }
  nextWorld.bounds = { ...(nextWorld.bounds || {}), ...bounds }
  return nextWorld
}

export function packCircles(items = [], { gap = 16, goldenAngle = Math.PI * (3 - Math.sqrt(5)) } = {}) {
  const sorted = [...items].sort((a, b) => (
    (b.radius - a.radius) || String(a.key || '').localeCompare(String(b.key || ''))
  ))
  const placed = []
  sorted.forEach((item, index) => {
    if (!placed.length) {
      placed.push({ ...item, x: 0, y: 0 })
      return
    }
    let distance = item.radius + gap
    let guard = 0
    let candidate = { x: 0, y: 0 }
    for (;;) {
      const angle = index * goldenAngle
      candidate = { x: Math.cos(angle) * distance, y: Math.sin(angle) * distance }
      const collides = placed.some(other => (
        Math.hypot(other.x - candidate.x, other.y - candidate.y) < other.radius + item.radius + gap
      ))
      if (!collides) break
      distance += 4
      guard += 1
      if (guard > 4000) break
    }
    placed.push({ ...item, x: Math.round(candidate.x), y: Math.round(candidate.y) })
  })
  const radius = placed.reduce((max, item) => Math.max(max, Math.hypot(item.x, item.y) + item.radius), 0)
  return { placed, radius }
}

/**
 * 字段气泡宽度：按标签估个够用的宽度（中文 12px/字，英文 7px/字）。
 *
 * 这里必须把**左右内边距 16px** 和一点呼吸位算进去：原来只留 26px，
 * 被 padding 吃光之后连「客户ID」都显示不全（实测 88% 的字段标签被截断）。
 * ƒ 派生角标改成绝对定位悬浮在角上，不再占正文宽度。
 */
export const FIELD_PILL_HORIZONTAL_CHROME = 30
/** 字段显示名：去掉尾部括号（枚举值 / 隐式关联说明），全名另存 fullLabel。 */
export function compactFieldLabel(label = '') {
  const text = String(label || '').trim()
  const stripped = text.replace(/[（(][^（()）]*[)）]\s*$/, '').trim()
  return stripped || text
}

export function fieldPillWidth(field = {}) {
  const label = compactFieldLabel(field.fieldAlias || field.fieldName || '')
  const weight = [...label].reduce((sum, ch) => sum + (/[\u4e00-\u9fff]/.test(ch) ? 12 : 7), 0)
  return Math.min(
    FIELD_MAX_PILL_WIDTH,
    Math.max(FIELD_MIN_PILL_WIDTH, weight + FIELD_PILL_HORIZONTAL_CHROME),
  )
}

/**
 * 通用「圆内铺小气泡」：**按圆的弦宽逐行铺满整个圆**——中间行最长、上下两端越来越短，
 * 气泡块本身就是圆的形状，圆内只留一点点缝（用户要求：上下左右就留一点点空隙）。
 *
 * 关键：行是**按真圆的弦宽**铺的，半径最后只加 `ringGap` 这么一点缝。
 * 之前是「先按内缩半径铺行、最后再补一次 padding + topReserve」——留白被算了两遍，
 * 所以圆边总有一圈明显空环。
 * `titleBand` 是圆顶留给标题的一条窄带（表名/对象名），除它之外四周都贴着边。
 */
export function layoutPillCircle(pills = [], {
  ringGap = TABLE_PADDING,
  minRadius = TABLE_MIN_RADIUS,
  gap = FIELD_PILL_GAP,
  pillHeight = FIELD_PILL_HEIGHT,
  // 圆顶给「名字」留的高度带：**两行**（中文名 + 英文技术名）才够。
  // 用户 2026-10-09：以前只有 26px，标题胶囊 + 英文名两行互相压字（英文名被遮住）——
  // 那个值是按"只有一行标题"算的，加英文名后必须一起放大，否则第一行字段气泡也会顶到名字上。
  titleBand = 44,
  fillRatio = 0.94,
  /**
   * 行块的纵向基准：
   *   · `'top'`（默认）—— 从「圆顶 + `titleBand`」往下铺。表圆用它：名字在圆内顶部，
   *     底部那点余量留给「就绪徽标」（`.mmc-table-readiness` 贴在圆底）；
   *   · `'center'` —— 行块在可用区里**居中**（等于把余量上下平分）。图谱渲染器的对象圆用它：
   *     那一档圆内**没有名字**（名字画在圆上方），若不居中，气泡会整体偏上、
   *     圆顶只剩一条缝而圆底空一大块（实测 顶14/底34，用户 2026-10-13 反馈"顶部空隙"）。
   */
  alignRows = 'top',
} = {}) {
  const items = (pills || []).filter(pill => pill && pill.label !== undefined && pill.label !== null)
  if (!items.length) {
    return { radius: minRadius, pills: [] }
  }
  const area = items.reduce((sum, pill) => sum + (pill.width || 60) * pillHeight, 0)
  // 气泡之间还有缝，按填充率折算需要的圆面积
  const estimate = Math.sqrt(Math.max(area, 1) / Math.PI / fillRatio)
  let radius = Math.max(minRadius, estimate + ringGap + titleBand / 2)
  let boxes = []

  const layOut = (targetRadius) => {
    const placed = []
    const usableRadius = Math.max(pillHeight * 1.5, targetRadius - ringGap)
    const rowStep = pillHeight + gap
    const usableHeight = usableRadius * 2 - titleBand
    const rowCount = Math.max(1, Math.floor((usableHeight + gap) / rowStep))
    // 行距按可用高度**均分**，而不是固定 pillHeight+gap：
    // 固定行距最后总在圆底剩一条没铺到的空带（实测能剩 40~70px），均分之后上下都贴着边。
    const pitch = Math.max(pillHeight + 2, usableHeight / rowCount)
    let index = 0
    for (let row = 0; row < rowCount && index < items.length; row += 1) {
      // 第一行从「圆顶 + 标题带」开始：气泡只在圆顶留那一条窄带，其余贴边
      const y = -usableRadius + titleBand + pitch * (row + 0.5)
      // 这一行的可用弦宽：取气泡上下沿里更靠外的那条（保证整块都在圆内）
      const outerY = Math.abs(y) + pillHeight / 2
      const half = Math.sqrt(Math.max(0, usableRadius * usableRadius - Math.min(outerY, usableRadius) ** 2))
      const available = Math.max(pillWidthOf(items[index]), half * 2)
      const rowItems = []
      let used = 0
      while (index < items.length) {
        const width = pillWidthOf(items[index])
        const next = used ? used + gap + width : width
        // 一行至少要放一个：单个放不下就让它溢出去，最后按外接圆兜底
        if (rowItems.length && next > available) break
        rowItems.push({ pill: items[index], width })
        used = next
        index += 1
        if (used >= available) break
      }
      let cursorX = -used / 2
      for (const entry of rowItems) {
        placed.push({
          ...entry.pill,
          x: Math.round(cursorX),
          y: Math.round(y - pillHeight / 2),
          width: entry.width,
          height: pillHeight,
        })
        cursorX += entry.width + gap
      }
    }
    // 'center'：行块在可用区里居中（余量上下平分）。放在这里而不是调用方，
    // 是为了让"收紧紧缩"那一轮重铺也吃到同一个基准（否则收紧后的坐标又会偏上）。
    if (alignRows === 'center' && placed.length) {
      const top = Math.min(...placed.map(box => box.y))
      const bottom = Math.max(...placed.map(box => box.y + box.height))
      const shift = Math.round(-(top + bottom) / 2)
      if (shift) for (const box of placed) box.y += shift
    }
    return placed
  }

  // 1) 先保证装得下：装不下就把圆放大重铺
  let circleRadius = radius
  boxes = layOut(circleRadius)
  for (let attempt = 0; attempt < 24 && boxes.length < items.length; attempt += 1) {
    circleRadius *= 1.06
    boxes = layOut(circleRadius)
  }
  // 2) 再逐步收紧：把半径压 6% 重铺，只要还装得下、且外接圆更小就采纳。
  //    之前的写法是「缩小半径但沿用旧坐标」，圆因此比气泡块大出一圈——正是"圆里空一片"的根因。
  let bestRadius = circumRadius(boxes)
  for (let attempt = 0; attempt < 12; attempt += 1) {
    const candidateCircle = Math.max(minRadius, bestRadius * 0.94)
    const candidate = layOut(candidateCircle)
    if (candidate.length < items.length) break
    const candidateRadius = circumRadius(candidate)
    if (candidateRadius >= bestRadius - 0.5) break
    boxes = candidate
    bestRadius = candidateRadius
  }
  // 3) 半径 = 实际外接圆 + 一点点缝（上下左右就贴着了）
  radius = Math.max(minRadius, Math.round(bestRadius + ringGap))
  return { radius, pills: boxes }
}

function pillWidthOf(pill = {}) {
  return pill.width || 60
}

/**
 * 属性小气泡的**环布局**（用户 2026-10-10：「对象内部属性排布换成图谱那套环布局」）。
 *
 * 和 `layoutPillCircle`（圆内按行扫描、铺成一块实心饼）不同，这里是**同心环**：
 *   - 从内往外一圈一圈摆，每圈按"弧长预算"放得下多少放多少（第 i 个占 `width + gap` 的弧长）；
 *   - 圆顶仍然留出标题带（中文名 + 英文技术名两行）——落在标题带角度范围里的槽位**跳过**，绕过去接着摆；
 *   - 一圈放不下就外扩一圈（`radius += pillHeight + ringGap`），直到放完；
 *   - 最后半径按**真实外接圆**收紧，和饼布局同一个收尾口径（不然圆里会空一大片）。
 *
 * 为什么做成"可切换"而不是直接替换：饼布局更省地方（同样半径能塞更多字段），环布局更像关系图谱、
 * 边缘处的文字更不容易互相压。两者的取舍是**观感偏好**，交给用户在「视图」里自己定，
 * 默认仍是饼布局（老样子不会变），切换入口见画布「视图 ▾ → 属性排布」。
 */
export function layoutPillRings(pills = [], {
  minRadius = 40,
  ringGap = 5,
  gap = FIELD_PILL_GAP,
  pillHeight = FIELD_PILL_HEIGHT,
  titleBand = 44,
  maxRings = 12,
} = {}) {
  const items = (pills || []).filter(pill => pill && pill.label !== undefined && pill.label !== null)
  if (!items.length) return { radius: minRadius, pills: [] }
  const placed = []
  const rest = [...items]
  let radius = Math.max(minRadius, Math.ceil(items.length > 0 ? pillHeight * 1.4 : minRadius))
  for (let ring = 0; ring < maxRings && rest.length; ring += 1) {
    const circumference = 2 * Math.PI * radius
    // 标题带占掉的圆心角（弦长 titleBand 对应的角），摆到这一段的槽位跳过
    const titleArc = 2 * Math.asin(Math.min(1, (titleBand / 2) / Math.max(radius, titleBand / 2)))
    const usable = Math.max(0, circumference - titleArc * radius)
    let used = 0
    let angle = -Math.PI / 2 + titleArc / 2 + (ring % 2 ? Math.PI / Math.max(3, rest.length) : 0)
    const ringItems = []
    while (rest.length) {
      const width = pillWidthOf(rest[0])
      const span = width + gap
      if (used && used + span > usable) break
      ringItems.push({ pill: rest[0], width })
      used += span
      angle += (span / radius)
      rest.shift()
    }
    // 这一圈摆下的东西：按累积弧长重新均匀铺满可用角（避免末尾留一段豁口）
    const total = ringItems.reduce((sum, entry) => sum + entry.width + gap, 0)
    const spread = ringItems.length > 1 ? Math.max(0, (usable - total)) : 0
    let cursor = -Math.PI / 2 + titleArc / 2
    const step = ringItems.length > 1 ? spread / (ringItems.length - 1) : 0
    for (const entry of ringItems) {
      const half = (entry.width / radius) / 2
      const a = cursor + half
      placed.push({
        ...entry.pill,
        // x/y 是**左上角**坐标（和饼布局同一个约定）
        x: Math.round(Math.cos(a) * radius - entry.width / 2),
        y: Math.round(Math.sin(a) * radius - pillHeight / 2),
        width: entry.width,
        height: pillHeight,
      })
      cursor += (entry.width / radius) + (gap / radius) + step / radius
    }
    // 下一圈：半径加一圈的高度
    radius += pillHeight + ringGap
  }
  // 兜底：万一环数上限用尽还有剩（超大对象），把剩下的按行塞进最外圈以内的空白
  if (rest.length) {
    const fallback = layoutPillCircle(rest, { minRadius: radius, ringGap, gap, pillHeight, titleBand })
    const outer = Math.max(radius, fallback.radius)
    for (const box of fallback.pills) {
      placed.push({ ...box, x: box.x, y: box.y })
    }
    return { radius: Math.max(minRadius, Math.round(Math.max(circumRadius(placed), outer) + ringGap)), pills: placed }
  }
  const bestRadius = circumRadius(placed)
  return {
    radius: Math.max(minRadius, Math.round(bestRadius + ringGap)),
    pills: placed,
  }
}

/**
 * 气泡块的**真实外接圆半径**（相对圆心 (0,0)）。
 *
 * 注意 box.x/box.y 是**左上角**坐标，不是中心坐标：早先这里写成
 * `|x| + width/2`，等于把整块宽度再加了半块，圆被撑到接近两倍大——
 * 这就是「圆里总空一大片、怎么调都填不满」的元凶（连测量探针都用了同一个错公式，
 * 所以数字看着有 85% 而肉眼很空）。
 */
function circumRadius(boxes = []) {
  return boxes.reduce((max, box) => {
    const left = box.x
    const right = box.x + box.width
    const top = box.y
    const bottom = box.y + box.height
    return Math.max(
      max,
      Math.hypot(left, top),
      Math.hypot(right, top),
      Math.hypot(left, bottom),
      Math.hypot(right, bottom),
    )
  }, 0)
}

/**
 * 表 = **纯圆**：字段小气泡（圆角矩形）按居中行摆在圆的中段。
 * 返回的字段坐标是**相对表圆心 (0,0)** 的局部坐标，由上层平移到世界坐标。
 */
export function layoutTableBubble(table = {}, { collapsed = false } = {}) {
  const fields = (table.fields || []).filter(field => field.fieldName)
  // 收起态：只留一颗圆，字段不画（圆里显示统计数字，见组件）
  if (collapsed) {
    return {
      radius: TABLE_MIN_RADIUS,
      fields: [],
      collapsed: true,
      fieldCount: fields.filter(field => !field.derived).length,
      derivedCount: fields.filter(field => field.derived).length,
    }
  }
  const layout = layoutPillCircle(fields.map(field => ({
    key: field.key || `field:${table.datasourceId}:${table.tableName}:${field.fieldName}`,
    kind: 'field',
    datasourceId: Number(table.datasourceId),
    tableName: table.tableName,
    fieldName: field.fieldName,
    // 显示名去掉尾部括号里的枚举/来源说明（「订单状态(PENDING/ACTIVE/…)」→「订单状态」）：
    // 这类名字动辄需要 200~320px，把气泡撑爆又读不出重点；全名留在 fullLabel 给悬停提示。
    label: compactFieldLabel(field.fieldAlias || field.fieldName),
    fullLabel: field.fieldAlias || field.fieldName,
    fieldType: field.fieldType || '',
    isPrimaryKey: Boolean(field.isPrimaryKey),
    /** 派生属性（文本结构化拆出来的）：小一号、虚线、带 ƒ，跟在本字段后面。 */
    derived: Boolean(field.derived),
    parentField: field.parentField || '',
    derivedCount: Number(field.derivedCount || 0),
    width: fieldPillWidth(field),
  })))
  return { radius: layout.radius, fields: layout.pills }
}

/** 数据来源 = 更大的**纯圆**：把表圆按螺旋塞进去，半径罩住所有表圆 + 留白。 */
export function layoutDatasourceBubble(datasource = {}, tables = [], { collapsed = false, collapsedTables = [] } = {}) {
  const collapsedTableSet = new Set((collapsedTables || []).map(String))
  const items = tables.map(table => {
    const tableKey = `table:${table.datasourceId}:${table.tableName}`
    const layout = layoutTableBubble(table, { collapsed: collapsedTableSet.has(tableKey) })
    return {
      /**
       * ⚠️ 2026-10-15（真机钉住）：先把入参表的**透传字段**带过来，再写下方的显式覆盖项。
       *
       * 这一层原来是"**重建**表对象"（只挑下面那几个固定键），于是 `mappingMeta` /
       * `pendingReviewCount` / `identity{Unscanned,NoIdentity,Candidate}Count` / `mappedFieldCount` /
       * `treeKey` 全被静默丢掉 —— 而画布渲染的表圆正是从 `world.datasource.tables`（`flatTables`）来的，
       * 后果两处：
       *   ① 收起态小标（用户拍板的**字段级「已分配/总字段」，如 `9/10`**）读 `table.mappingMeta` 恒为空，
       *      静默退化成老的「已建模 / 未建模」0/1 标签（真机实测：收起 `06_观测数据_2025` 显示「已建模」）；
       *   ② 表圆上的「类型待复核 N / 主键候选 N / 身份未定 N / 映射 N/M」就绪徽标恒不显示
       *      （`tableReadinessBadges` 读的就是这些字段）—— 与「数据来源」侧栏"同源"的承诺落空。
       * 新增任何"侧栏→画布"透传字段时，这里不用再补：展开即全带；下面的显式字段必须排在展开之后。
       */
      ...table,
      key: `table:${table.datasourceId}:${table.tableName}`,
      kind: 'table',
      datasourceId: Number(table.datasourceId),
      tableName: table.tableName,
      tableAlias: table.tableAlias || '',
      title: table.tableAlias || table.tableName,
      subtitle: table.tableAlias && table.tableAlias !== table.tableName ? table.tableName : '',
      // 收起时布局不再返回 fields，用布局自己给出的计数
      fieldCount: layout.collapsed ? layout.fieldCount : (layout.fields || []).filter(item => !item.derived).length,
      derivedCount: layout.collapsed ? layout.derivedCount : (layout.fields || []).filter(item => item.derived).length,
      collapsed: Boolean(layout.collapsed),
      mappingStatus: table.mappingStatus || '',
      radius: layout.radius,
      fields: layout.fields,
    }
  })
  // 折叠的数据来源：只画源圆本身，表全收起来（表多了先看全貌）
  if (collapsed) {
    return {
      key: `ds:${datasource.id}`,
      kind: 'datasource',
      datasourceId: Number(datasource.id),
      title: datasource.name || t('数据来源 {0}', [datasource.id]),
      type: datasource.type || '',
      tableCount: tables.length,
      collapsed: true,
      collapsedTables: items.map(item => ({
        key: item.key,
        tableName: item.tableName,
        title: item.title,
        fieldCount: item.fieldCount,
      })),
      radius: DATASOURCE_MIN_RADIUS,
      tables: [],
    }
  }
  const { placed, radius } = packCircles(items, { gap: TABLE_CIRCLE_GAP })
  return {
    key: `ds:${datasource.id}`,
    kind: 'datasource',
    datasourceId: Number(datasource.id),
    title: datasource.name || t('数据来源 {0}', [datasource.id]),
    type: datasource.type || '',
    tableCount: tables.length,
    collapsed: false,
    radius: Math.max(DATASOURCE_MIN_RADIUS, Math.round(radius + DATASOURCE_PADDING + 18)),
    tables: placed,
  }
}

/**
 * 世界布局：数据来源大圆按螺旋排开，得到一片「星云」。
 * 默认**不分层级**：所有表、所有字段一起铺（用户 2026-09-30：「爆炸开，像星云一样，去选星云」）。
 * 所有坐标都是绝对世界坐标（数据来源圆心、表圆心、字段小气泡左上角）。
 */
export function buildBubbleWorld({ datasources = [], tables = [], relations = [], collapsedDatasources = [], collapsedTables = [] } = {}) {
  const collapsedSourceSet = new Set((collapsedDatasources || []).map(String))
  const tablesByDatasource = new Map()
  for (const table of tables) {
    const key = Number(table.datasourceId)
    const list = tablesByDatasource.get(key) || []
    list.push(table)
    tablesByDatasource.set(key, list)
  }
  const sorted = [...datasources].sort((a, b) => Number(a.id) - Number(b.id))
  const sourceBubbles = sorted
    .map(datasource => layoutDatasourceBubble(
      datasource,
      tablesByDatasource.get(Number(datasource.id)) || [],
      { collapsed: collapsedSourceSet.has(String(datasource.id)), collapsedTables },
    ))
    // 折叠的源没有 tables，但它是**故意**不画的，不能当成"空源"过滤掉
    .filter(bubble => bubble.tables.length || bubble.collapsed)

  const { placed, radius } = packCircles(sourceBubbles, { gap: DATASOURCE_CIRCLE_GAP })
  const worldBubbles = placed.map(bubble => {
    const cx = Math.round(bubble.x)
    const cy = Math.round(bubble.y)
    const absoluteTables = (bubble.tables || []).map(table => {
      const tableCx = cx + table.x
      const tableCy = cy + table.y
      return {
        ...table,
        // 表自带"我属于哪个源"（用户 2026-10-10 十二次反馈：不再画数据来源大圈之后，
        // 多源并存时靠这个在表上标出来源；单源时界面不显示，零噪音）
        datasourceName: bubble.title,
        datasourceType: bubble.type,
        cx: tableCx,
        cy: tableCy,
        fields: (table.fields || []).map(field => ({
          ...field,
          x: tableCx + field.x,
          y: tableCy + field.y,
        })),
      }
    })
    return { ...bubble, cx, cy, tables: absoluteTables }
  })

  const bounds = worldBubbles.reduce(
    (accumulator, bubble) => ({
      minX: Math.min(accumulator.minX, bubble.cx - bubble.radius),
      minY: Math.min(accumulator.minY, bubble.cy - bubble.radius),
      maxX: Math.max(accumulator.maxX, bubble.cx + bubble.radius),
      maxY: Math.max(accumulator.maxY, bubble.cy + bubble.radius),
    }),
    { minX: Infinity, minY: Infinity, maxX: -Infinity, maxY: -Infinity },
  )
  if (!worldBubbles.length) {
    bounds.minX = 0; bounds.minY = 0; bounds.maxX = 0; bounds.maxY = 0
  }
  bounds.worldRadius = Math.round(radius)
  return { datasources: worldBubbles, relations, bounds }
}

/**
 * 可被框选命中的图形：数据来源圆、表圆（`cx/cy/radius`）与字段小气泡（`x/y/width/height`）。
 * 默认全给（所有表所有字段都画在画布上）；`level` 只是留给「按层级收窄候选」的可选能力。
 */
export function buildSelectableRects({ world, level = DETAIL_LEVEL_FIELD } = {}) {
  const rects = []
  for (const datasource of world?.datasources || []) {
    // ⚠️ 数据来源圆**不再进候选**（用户 2026-10-10 十二次反馈：左侧那个大圈没必要、还容易误触）。
    // 它现在既看不见也不该被框选命中——否则框选会选到"看不见的整源"，
    // 接着一拖就把整个源搬走，正是用户说的误触。
    // 数据来源这个维度改由顶部筛选（`activeDatasourceIds`）承担。
    if (level === DETAIL_LEVEL_DATASOURCE) continue
    for (const table of datasource.tables || []) {
      rects.push({
        key: table.key,
        kind: 'table',
        datasourceId: table.datasourceId,
        tableName: table.tableName,
        cx: table.cx,
        cy: table.cy,
        radius: table.radius,
      })
      if (level !== DETAIL_LEVEL_FIELD) continue
      for (const field of table.fields || []) {
        rects.push({
          key: field.key,
          kind: 'field',
          datasourceId: field.datasourceId,
          tableName: field.tableName,
          fieldName: field.fieldName,
          x: field.x,
          y: field.y,
          width: field.width,
          height: field.height,
        })
      }
    }
  }
  return rects
}

/** 按 key 找气泡（圆或小气泡）；双击放大 / 面包屑 / 聚焦选中项都用它。 */
export function findBubbleRect(world, key = '') {
  const target = String(key || '')
  if (!target) return null
  for (const datasource of world?.datasources || []) {
    if (datasource.key === target) return datasource
    for (const table of datasource.tables || []) {
      if (table.key === target) return table
      for (const field of table.fields || []) {
        if (field.key === target) return field
      }
    }
  }
  return null
}

/** 单个图形的世界包围盒（圆用 cx/cy/radius，小气泡用 x/y/width/height）。 */
export function bubbleBounds(shape = {}) {
  if (Number(shape.radius || 0) > 0) {
    return {
      minX: shape.cx - shape.radius,
      minY: shape.cy - shape.radius,
      maxX: shape.cx + shape.radius,
      maxY: shape.cy + shape.radius,
    }
  }
  return {
    minX: shape.x,
    minY: shape.y,
    maxX: shape.x + shape.width,
    maxY: shape.y + shape.height,
  }
}

function boundsOfShape(shape = {}) {
  return bubbleBounds(shape)
}

/** 一批 key 的世界包围盒（聚焦选中项用）。 */
export function bubbleBoundsOfKeys(world, keys = []) {
  const boxes = (keys || []).map(key => findBubbleRect(world, key)).filter(Boolean).map(boundsOfShape)
  if (!boxes.length) return null
  return boxes.reduce(
    (accumulator, box) => ({
      minX: Math.min(accumulator.minX, box.minX),
      minY: Math.min(accumulator.minY, box.minY),
      maxX: Math.max(accumulator.maxX, box.maxX),
      maxY: Math.max(accumulator.maxY, box.maxY),
    }),
    { minX: Infinity, minY: Infinity, maxX: -Infinity, maxY: -Infinity },
  )
}
/**
 * 减选：框到的 key 要连带把「它管辖的子级」一起从选择里减掉。
 * 只从**表/对象**这一级往下展开——数据来源圆/域圆几何上包含一切，
 * 「碰到就算」必然命中它，若也从它展开，Alt 一小框就会把整片都减没（实测过）。
 */
export function expandSelectionForRemoval({ hits = [], selectionKeys = [] } = {}) {
  const dropped = new Set(hits)
  const parts = key => String(key).split(':')
  for (const hit of hits) {
    const [kind, datasourceId, tableName] = parts(hit)
    if (kind !== 'table' && kind !== 'object') continue
    for (const key of selectionKeys) {
      const [childKind, childDatasource, childTable] = parts(key)
      const sameTable = childDatasource === datasourceId && childTable === tableName
      if (!sameTable) continue
      if (childKind === 'field' || childKind === 'attribute' || childKind === 'table') dropped.add(key)
    }
  }
  return [...dropped]
}

/**
 * 框选：世界坐标矩形与气泡矩形求交（**碰到就算**，与 Windows 资源管理器/访达一致；
 * 用户 2026-09-30 明确要的是「像桌面框选 N 个图标」的手感）。
 *
 * 嵌套气泡要额外守一条：**命中了子级就不再算祖先**——数据来源气泡包着所有表，
 * 若按纯相交计算，框一张表会连带把整个数据来源选中，进而展开成全部字段。
 * 所以按最细命中层级收敛：碰到字段就只要字段，否则碰到表就只要表，再否则才要数据来源。
 */
/** 图形粒度：命中最细的一层就不再算祖先（左右两片星云各自一套命名）。 */
const KIND_LEVEL = Object.freeze({
  datasource: 0,
  domain: 0,
  table: 1,
  object: 1,
  field: 2,
  attribute: 2,
})

export function marqueeSelection(rect = {}, rects = [], { mode = 'touch' } = {}) {
  const left = Math.min(rect.x, rect.x + rect.width)
  const top = Math.min(rect.y, rect.y + rect.height)
  const right = Math.max(rect.x, rect.x + rect.width)
  const bottom = Math.max(rect.y, rect.y + rect.height)
  const hit = (item) => {
    const radius = Number(item.radius || 0)
    if (radius > 0) {
      // 圆：矩形与圆求交（最近点距离 ≤ 半径）；contain 模式要求整个圆落在矩形里
      if (mode === 'contain') {
        return item.cx - radius >= left && item.cx + radius <= right
          && item.cy - radius >= top && item.cy + radius <= bottom
      }
      const nearestX = Math.max(left, Math.min(item.cx, right))
      const nearestY = Math.max(top, Math.min(item.cy, bottom))
      return Math.hypot(item.cx - nearestX, item.cy - nearestY) <= radius
    }
    if (mode === 'contain') {
      return item.x >= left && item.y >= top && item.x + item.width <= right && item.y + item.height <= bottom
    }
    return item.x < right && item.x + item.width > left && item.y < bottom && item.y + item.height > top
  }
  const hits = rects.filter(hit)
  if (mode === 'contain') return hits.map(item => item.key)
  // 命中最细的一层就不再算祖先：左片星云是 数据来源 < 表 < 字段，右片是 业务域 < 对象 < 属性
  const levelOf = (item) => KIND_LEVEL[item.kind] ?? 0
  const finestLevel = hits.reduce((max, item) => Math.max(max, levelOf(item)), -1)
  return hits.filter(item => levelOf(item) === finestLevel).map(item => item.key)
}

/**
 * 选中项 → 要落进桶里的字段清单。
 * 规则：字段直接给字段；表给它的全部字段；数据来源给它下面所有表的全部字段。
 * 表格里明确标为忽略的字段不参与（由 `ignoredFieldKeys` 判定）。
 */
export function expandSelectionToFields({
  selectionKeys = [],
  tables = [],
  ignoredFieldKeys = [],
} = {}) {
  const selected = new Set((selectionKeys || []).map(String))
  const ignored = new Set((ignoredFieldKeys || []).map(String))
  const rows = []
  const seen = new Set()
  const pushField = (table, field) => {
    const key = `field:${table.datasourceId}:${table.tableName}:${field.fieldName}`
    if (ignored.has(key) || seen.has(key)) return
    seen.add(key)
    rows.push({
      key,
      datasourceId: Number(table.datasourceId),
      datasourceName: table.datasourceName || '',
      tableName: table.tableName,
      fieldName: field.fieldName,
      fieldAlias: field.fieldAlias || field.comment || '',
      fieldType: field.fieldType || field.type || '',
      isPrimaryKey: Boolean(field.isPrimaryKey || field.primary_key),
    })
  }
  for (const table of tables) {
    const tableKey = `table:${table.datasourceId}:${table.tableName}`
    const datasourceKey = `ds:${table.datasourceId}`
    const tableSelected = selected.has(tableKey) || selected.has(datasourceKey)
    for (const field of table.fields || []) {
      const fieldKey = `field:${table.datasourceId}:${table.tableName}:${field.fieldName}`
      if (!tableSelected && !selected.has(fieldKey)) continue
      pushField(table, field)
    }
  }
  return rows
}

/** AI 建议索引：表/字段徽章 + 快捷选择分组（找不到的引用会被服务端先丢掉）。 */
export function buildAdviceIndex(advice = null) {
  const tableBadges = new Map()
  const fieldBadges = new Map()
  const quickSelectGroups = []
  if (!advice || typeof advice !== 'object') {
    return { tableBadges, fieldBadges, quickSelectGroups, notes: [], summary: {} }
  }
  const tableKeyOf = (item = {}) => `table:${Number(item.datasource_id || item.datasourceId)}:${item.table_name || item.tableName}`
  const fieldKeyOf = (item = {}) => {
    const tableKey = tableKeyOf(item)
    return `field:${tableKey.slice('table:'.length)}:${item.field_name || item.fieldName}`
  }
  // 同一张表可以同时被建议成对象、又建议与别的表合并：徽章按 kind 收成数组，
  // 展示取 `primaryTableBadge`（忽略 > 拆分 > 合并 > 对象候选），快捷选择按全部徽章取键
  const pushTableBadge = (key, badge) => {
    const list = tableBadges.get(key) || []
    list.push(badge)
    tableBadges.set(key, list)
  }

  for (const object of advice.objects || []) {
    for (const table of object.tables || []) {
      pushTableBadge(tableKeyOf(table), {
        kind: 'object_candidate',
        tone: 'object',
        label: t('建议对象：{0}', [object.name_zh || object.name_en || object.key]),
        detail: (object.reasons || []).join('；'),
        objectKey: object.key,
        confidence: object.confidence,
      })
    }
  }
  for (const split of advice.splits || []) {
    const key = tableKeyOf(split)
    pushTableBadge(key, {
      kind: 'split',
      tone: 'split',
      label: t('建议拆分{0}', [(split.objects || []).length ? t('为 {0} 个对象', [split.objects.length]) : '']),
      detail: split.reason || '',
      confidence: split.confidence,
    })
    quickSelectGroups.push({
      key: `split:${key}`,
      label: t('建议拆分的表（{0}）', [(split.objects || []).length || 1]),
      tone: 'split',
      selectionKeys: [key],
    })
  }
  for (const merge of advice.merges || []) {
    for (const table of merge.tables || []) {
      pushTableBadge(tableKeyOf(table), {
        kind: 'merge',
        tone: 'merge',
        label: t('建议与 {0} 张表合并', [(merge.tables || []).length - 1]),
        detail: merge.reason || '',
        confidence: merge.confidence,
      })
    }
    quickSelectGroups.push({
      key: `merge:${(merge.tables || []).map(tableKeyOf).join('+')}`,
      label: t('建议合并的一组（{0}）', [(merge.tables || []).length]),
      tone: 'merge',
      selectionKeys: (merge.tables || []).map(tableKeyOf),
    })
  }
  for (const table of advice.ignored_tables || []) {
    pushTableBadge(tableKeyOf(table), {
      kind: 'ignore',
      tone: 'ignore',
      label: t('建议忽略整表'),
      detail: table.reason || '',
    })
  }
  const ignoredFieldKeys = []
  for (const field of advice.ignored_fields || []) {
    const key = fieldKeyOf(field)
    fieldBadges.set(key, {
      kind: 'ignore',
      tone: 'ignore',
      label: t('建议忽略该字段'),
      detail: field.reason || '',
    })
    ignoredFieldKeys.push(key)
  }
  if (ignoredFieldKeys.length) {
    quickSelectGroups.push({
      key: 'ignored-fields',
      label: t('建议忽略的字段（{0}）', [ignoredFieldKeys.length]),
      tone: 'ignore',
      selectionKeys: ignoredFieldKeys,
    })
  }
  const keysByKind = kind => [...tableBadges.entries()]
    .filter(([, list]) => list.some(badge => badge.kind === kind))
    .map(([key]) => key)
  const grouped = [
    { kind: 'object_candidate', tone: 'object', key: 'object-candidates', label: t('建议成对象的表') },
    { kind: 'merge', tone: 'merge', key: 'merge-tables', label: t('建议合并的表') },
    { kind: 'split', tone: 'split', key: 'split-tables', label: t('建议拆分的表') },
    { kind: 'ignore', tone: 'ignore', key: 'ignored-tables', label: t('建议忽略的表') },
  ]
  for (const item of grouped.reverse()) {
    const keys = keysByKind(item.kind)
    if (!keys.length) continue
    quickSelectGroups.unshift({
      key: item.key,
      label: `${item.label}（${keys.length}）`,
      tone: item.tone,
      selectionKeys: keys,
    })
  }
  return {
    tableBadges,
    fieldBadges,
    quickSelectGroups,
    ignoredFieldKeys,
    notes: advice.notes || [],
    summary: advice.summary || {},
    objects: advice.objects || [],
  }
}

const BADGE_PRIORITY = { ignore: 4, split: 3, merge: 2, object_candidate: 1 }

/** 表行上只显示一条徽章：按「忽略 > 拆分 > 合并 > 对象候选」取优先级最高的一条。 */
export function primaryTableBadge(index, tableKey) {
  const list = index?.tableBadges?.get(tableKey) || []
  if (!list.length) return null
  return [...list].sort((a, b) => (BADGE_PRIORITY[b.kind] || 0) - (BADGE_PRIORITY[a.kind] || 0))[0]
}

/** 右侧桶的统计（状态栏与写入按钮都用它）。
 *
 * 口径与 `buildCanvasCommitPayload` 对齐：**只有真的拖进了新属性的桶才算「要写入的对象」**，
 * 本体已有但这次没补属性的对象只是展示，不该出现在「写入 9 个对象」里。
 */
export function summarizeBuckets(buckets = []) {
  let objectCount = 0
  let attributeCount = 0
  let skippedSlots = 0
  let existingBucketCount = 0
  const seenSources = new Set()
  for (const bucket of buckets) {
    if (bucket.existing) existingBucketCount += 1
    let contributed = 0
    for (const attribute of bucket.attributes || []) {
      const key = `${attribute.datasourceId}:${attribute.tableName}:${attribute.fieldName}`
      if (seenSources.has(key)) {
        skippedSlots += 1
        continue
      }
      seenSources.add(key)
      attributeCount += 1
      contributed += 1
    }
    if (contributed) objectCount += 1
  }
  return { objectCount, attributeCount, skippedSlots, existingBucketCount }
}

/**
 * 决策行的稳定键（与后端裁决清单的行键同口径：数据来源 + 表/字段）。
 * 用它做**行级合并** —— 后端 `_merge_draft_payload` 只对 objects/domains 段内合并，
 * `payload.decisions` 是整键覆盖（谁后存谁赢），两个入口并发编辑会互相抹掉；
 * 而 decisions 又是写门禁 `object_decisions` 的依据，抹掉 = 门禁口径被静默改变。
 */
export function decisionRowKey(row = {}) {
  const target = row.target || {}
  const kind = target.kind === 'field' ? 'field' : 'table'
  const datasourceId = Number(target.datasource_id || target.datasourceId || 0)
  const tableName = String(target.table_name || target.tableName || '')
  const fieldName = String(target.field_name || target.fieldName || '')
  return `${datasourceId}:${kind}:${tableName}:${kind === 'field' ? fieldName : ''}`
}

/** 决策行的内容指纹（只算合并关心的字段），用来判断「别人是否改过这一行」 */
export function decisionRowSignature(row = {}) {
  const actions = Array.isArray(row.actions) ? [...row.actions].sort().join(',') : ''
  return [row.boundary || '', row.state || 'proposed', actions, row.table_comment || ''].join('|')
}

/**
 * 保存前的行级合并：**以服务端最新为准**，只把我改过的行覆盖上去。
 * 返回 `{ rows, changedElsewhere, applied, added }`：changedElsewhere 用于如实提示
 * 「别的入口也改过，已按行合并，没有覆盖对方的内容」。
 */
export function mergeDecisionRows({ latest = [], mine = [], dirtyKeys = [] } = {}) {
  const dirty = new Set((dirtyKeys || []).map(String))
  const mineByKey = new Map()
  for (const row of mine) mineByKey.set(decisionRowKey(row), row)

  const rows = []
  const seen = new Set()
  let changedElsewhere = 0
  let applied = 0
  let added = 0

  for (const row of latest) {
    const key = decisionRowKey(row)
    if (seen.has(key)) continue
    seen.add(key)
    const own = mineByKey.get(key)
    if (own && dirty.has(key)) {
      rows.push(own)
      applied += 1
      continue
    }
    // 我没动这一行：保留服务端版本；它与我加载时看到的不一致 → 说明别人改了它
    if (own && decisionRowSignature(own) !== decisionRowSignature(row)) changedElsewhere += 1
    rows.push(row)
  }
  // 我新建的行（服务端还没有）追加进去
  for (const row of mine) {
    const key = decisionRowKey(row)
    if (seen.has(key) || !dirty.has(key)) continue
    seen.add(key)
    rows.push(row)
    added += 1
  }
  return { rows, changedElsewhere, applied, added }
}

/**
 * 对象身份字段列表（**兼容旧数据**）：老桶只有 `identity.fieldName` 单字段，
 * 新桶带 `identity.fieldNames` 复合主键。所有判定都走这里，避免到处写兼容分支。
 */
export function identityFieldsOfBucket(bucket) {
  const listed = Array.isArray(bucket?.identity?.fieldNames)
    ? bucket.identity.fieldNames.map(field => String(field || '').trim()).filter(Boolean)
    : []
  if (listed.length) return listed
  const single = String(bucket?.identity?.fieldName || '').trim()
  return single ? [single] : []
}

/** 某个属性是不是这个对象的身份字段（支持复合主键）。 */
export function isIdentityAttributeOfBucket(bucket, attribute) {
  if (!bucket?.identity || !attribute) return false
  if (bucket.identity.tableName !== attribute.tableName) return false
  return identityFieldsOfBucket(bucket).includes(String(attribute.fieldName || ''))
}

/**
 * 复合主键要显式给后端 `identity_rule`（单字段仍走旧的 `identity` 让后端自己建，行为不变）。
 *
 * 形状**逐字对齐**后端 `services/direct_mapping_proposal.py::_build_identity_rule`：
 * - `source_key_fields` 存**裸字段名**（表由 `primary_source_table` 承担；写成 `表.字段`
 *   会让范围门禁按字面找字段而报 not_found，整批被拒）；
 * - 多字段 `id_expression` 是 `hash_v1({表.字段},...)`，**不带前缀**（后端复合形态就是如此）。
 */
export function compositeIdentityRule(bucket) {
  const fields = identityFieldsOfBucket(bucket)
  const table = String(bucket?.identity?.tableName || '').trim()
  if (!bucket?.identity || fields.length < 2 || !table) return {}
  return {
    datasource_id: Number(bucket.identity.datasourceId) || 0,
    primary_source_table: table,
    source_key_fields: fields,
    strategy: 'composite_key',
    id_expression: `hash_v1(${fields.map(field => `{${table}.${field}}`).join(', ')})`,
  }
}

/** 把桶（画布裁决）折算成后端 `manual-canvas-commit` 的 payload。 */
export function buildCanvasCommitPayload({ buckets = [], extraDomains = [], draftRelations = [] } = {}) {
  const domains = new Map()
  for (const item of extraDomains) {
    const key = String(item?.domainKey || item?.name || '').trim()
    if (key) domains.set(key, { domain_key: key, name_zh: item.nameZh || key })
  }
  const objects = []
  for (const bucket of buckets) {
    const attributes = bucket.attributes || []
    // 没有新拖入属性的桶不写：既有对象没被补属性时写它只是空 upsert
    if (!attributes.length) continue
    const originTables = []
    const seenTables = new Set()
    for (const attribute of attributes) {
      const tableKey = `${attribute.datasourceId}:${attribute.tableName}`
      if (seenTables.has(tableKey)) continue
      seenTables.add(tableKey)
      originTables.push({ datasource_id: Number(attribute.datasourceId), table_name: attribute.tableName })
    }
    const domainKey = String(bucket.domainKey || '').trim()
    if (domainKey && !domains.has(domainKey)) domains.set(domainKey, { domain_key: domainKey, name_zh: domainKey })
    objects.push({
      candidate_key: bucket.key,
      class_name: bucket.className || '',
      name_zh: bucket.nameZh || '',
      name_en: bucket.nameEn || '',
      domain: domainKey,
      table_name: attributes[0]?.tableName || '',
      existing: Boolean(bucket.existing),
      identity_rule: bucket.identityRule || compositeIdentityRule(bucket),
      source_refs: bucket.sourceRefs || [],
      identity: bucket.identity
        ? {
          datasource_id: Number(bucket.identity.datasourceId),
          table_name: bucket.identity.tableName,
          // 复合主键时 field_name 给第一个（后端只在没有 identity_rule 时才用它），
          // 真正的组合靠上面的 identity_rule.source_key_fields + id_expression
          field_name: bucket.identity.fieldName,
          field_names: identityFieldsOfBucket(bucket),
        }
        : {},
      origin_tables: originTables,
      attributes: attributes.map(attribute => ({
        name_en: attribute.nameEn || attribute.fieldName,
        name_zh: attribute.nameZh || attribute.fieldAlias || attribute.fieldName,
        governance_type: attribute.dataType || attribute.fieldType || 'varchar',
        is_identity: Boolean(!attribute.derived && isIdentityAttributeOfBucket(bucket, attribute)),
        existing_attribute: false,
        edited: true,
        source: {
          datasource_id: Number(attribute.datasourceId),
          table_name: attribute.tableName,
          field_name: attribute.fieldName,
        },
        // 派生属性：带上 generation_spec（strategy=derived + 表达式/规则），后端按派生属性落库
        ...(attribute.generationSpec && Object.keys(attribute.generationSpec).length
          ? { generation_spec: attribute.generationSpec }
          : {}),
      })),
    })
  }
  return {
    objects,
    domains: [...domains.values()],
    include_relationships: true,
    // 用户在画布上**连出来的关系**（草稿）：显式带给后端，与自动推导的关系合并
    // （用户 2026-10-10 十七次反馈：右侧画布要和关系图谱一样能"连接关系"，那就必须能落库）。
    relationships: (draftRelations || []).map(relation => ({
      from_class: String(relation.from_class || ''),
      to_class: String(relation.to_class || ''),
      edge_alias: String(relation.edge_alias || ''),
      edge_name: String(relation.edge_name || ''),
    })).filter(item => item.from_class && item.to_class),
  }
}

// ── 右侧本体星云：业务域圆 → 对象圆 → 属性小气泡（与左侧同一套语言）────────────
/** 属性胶囊宽度：按字数估（中文 12px、其余 7px）+ 内边距，再夹到上下限。 */
function attributePillWidth(label) {
  return Math.min(
    FIELD_MAX_PILL_WIDTH,
    Math.max(FIELD_MIN_PILL_WIDTH, [...String(label)].reduce((sum, ch) => sum + (/[\u4e00-\u9fff]/.test(ch) ? 12 : 7), 0) + 24),
  )
}

/**
 * 对象的**属性清单**（用户 2026-10-10 十九次反馈：图谱渲染器只画对象圆，属性必须有去处）。
 *
 * 这是"某个对象有哪些属性"的**唯一构造处**：星云里的属性胶囊、以及点选对象后右侧的
 * 「对象属性」面板，都从这一份行数据渲染（`layoutObjectBubble` 直接拿它排布），
 * 免得两处各拼一套 label/来源/徽标，日子久了必然打架。
 *
 * ⚠️ 为什么不能直接复用星云的 `pills`：**对象一收起，`pills` 就是空数组**（对象默认全收起），
 * 而"收起状态下看一眼它有哪些属性"恰恰是这个清单最主要的用途。
 */
export function objectAttributeRows(bucket = {}) {
  const rows = []
  for (const attribute of bucket.attributes || []) {
    const label = attribute.nameZh || attribute.fieldAlias || attribute.fieldName || ''
    const tableName = String(attribute.tableName || '')
    const fieldName = String(attribute.fieldName || '')
    rows.push({
      key: `attr:${bucket.key}:${attribute.datasourceId}:${tableName}:${fieldName}${attribute.derived ? `::${attribute.nameEn || attribute.nameZh}` : ''}`,
      kind: 'attribute',
      bucketKey: bucket.key,
      datasourceId: Number(attribute.datasourceId),
      tableName,
      fieldName,
      nameEn: String(attribute.nameEn || ''),
      label,
      width: attributePillWidth(label),
      isNew: true,
      existing: false,
      derived: Boolean(attribute.derived),
      derivedFrom: attribute.derivedFrom || '',
      pending: Boolean(bucket.pending),
      isIdentity: isIdentityAttributeOfBucket(bucket, attribute),
      /** 「表.字段」——属性是从哪儿来的 */
      sourceText: [tableName, fieldName].filter(Boolean).join('.'),
    })
  }
  for (const attribute of bucket.existingAttributes || []) {
    const label = attribute.nameZh || attribute.fieldName || ''
    const fieldName = String(attribute.fieldName || '')
    // 本体已有属性：来源字段只在 `sourceFieldRefs` / `sourceFieldName` 里（老数据可能两者都没有）
    const refs = attribute.sourceFieldRefs || {}
    const sourceTable = String(refs.table_name || refs.tableName || '')
    const sourceField = String(refs.field_name || refs.fieldName || attribute.sourceFieldName || '')
    rows.push({
      key: `existing:${bucket.key}:${attribute.key || attribute.fieldName}`,
      kind: 'attribute',
      bucketKey: bucket.key,
      fieldName,
      nameEn: fieldName,
      label,
      width: attributePillWidth(label),
      isNew: false,
      existing: true,
      derived: false,
      isIdentity: false,
      pending: Boolean(bucket.pending),
      sourceText: [sourceTable, sourceField].filter(Boolean).join('.') || fieldName,
    })
  }
  return rows
}

/**
 * 对象 = 纯圆：属性小气泡（圆角矩形）居中铺在圆里。
 * 新拖进来的属性（`isNew`）与本体已有的属性（`existing`）用不同底色区分。
 */
export function layoutObjectBubble(bucket = {}, { collapsed = false, pillLayout = 'disc', titleBand = OBJECT_TITLE_BAND_DOM, alignRows = 'top' } = {}) {
  // 收起态：只留一颗**实心圆**（域色填充），名字进圆内、其余信息走徽标（用户 2026-10-09）。
  // 半径 40 装不下"名字 + 一行徽标"，放到 56（≈112px）才不憋屈。
  if (collapsed) {
    return {
      radius: COLLAPSED_OBJECT_RADIUS,
      pills: [],
      collapsed: true,
      newAttributeCount: (bucket.attributes || []).length,
      derivedCount: (bucket.attributes || []).filter(attribute => attribute.derived).length,
      existingAttributeCount: (bucket.existingAttributes || []).length,
    }
  }
  const pills = objectAttributeRows(bucket)
  // titleBand 与表格圆保持一致（两行名字：中文名 + 英文技术名），
  // 但**图谱渲染器**下名字画在圆外 ⇒ 调用方传 0（见 `OBJECT_TITLE_BAND_GRAPH` 的注释）
  // 属性排布：饼布局（默认，省地方）或环布局（图谱那套同心环，用户 2026-10-10 可切换）
  const layout = pillLayout === 'ring'
    ? layoutPillRings(pills, { minRadius: 40, ringGap: 5, titleBand })
    : layoutPillCircle(pills, { minRadius: 40, ringGap: 5, titleBand, alignRows })
  return { radius: layout.radius, pills: layout.pills }
}

/**
 * 一个业务域里的对象条目（**只算大小与内容，不算位置**）。
 * 位置由 `layoutOntologyCircles`（关系图谱那套 dagre 分层）统一给（用户 2026-10-09 方案 A）。
 */
export function domainObjectItems(domain = {}, buckets = [], { collapsedObjects = [], pillLayout = 'disc', titleBand = OBJECT_TITLE_BAND_DOM, alignRows = 'top' } = {}) {
  const collapsedObjectSet = new Set((collapsedObjects || []).map(String))
  return buckets.map(bucket => {
    const layout = layoutObjectBubble(bucket, { collapsed: collapsedObjectSet.has(String(bucket.key)), pillLayout, titleBand, alignRows })
    const expandedLayout = layout.collapsed ? layoutObjectBubble(bucket, { collapsed: false, pillLayout, titleBand, alignRows }) : layout
    // 收起态的**视觉**半径：按展开尺寸的一半收（夹在 56~112）。
    const visualRadius = layout.collapsed
      ? Math.round(Math.min(112, Math.max(COLLAPSED_OBJECT_RADIUS, expandedLayout.radius * 0.5)))
      : layout.radius
    // 布局半径 = **实际画出来的**半径（用户 2026-10-10 十一次反馈，推翻 2026-10-09 那条）。
    //
    // 原来恒用"展开态半径"，理由是"收起/展开只改圆的视觉大小、位置与域圆都不动"。
    // 但右侧画布现在**默认全收起**，于是每个对象都按"能装 40 个属性气泡"的大半径占位：
    // 22 个对象的世界宽到 3500px，自动装下全部只剩 0.23 倍 ⇒ 对象圆十几像素、名字全糊在一起
    // （用户："右侧画布的表现不对"）。
    // 现在按实际尺寸排：默认收起时世界约缩到 1/3，自动档位升到 0.6 上下，对象圆 ≈70 屏幕像素、
    // 圆下名字彼此不再压——正是关系图谱那个观感。
    // 代价：展开某个对象时它所在的星云会重排一次；这本来就是"展开＝要占更大地方"的合理结果，
    // 而且世界容器已有 `.is-relayout` 的 0.3s 过渡，不会瞬移。
    const layoutRadius = visualRadius
    return {
      key: `object:${bucket.key}`,
      kind: 'object',
      bucketKey: bucket.key,
      // 带上域 key：画布按「与关系图谱同一套域色」给收起态实心圆上色（用户 2026-10-09）
      domainKey: domain.domainKey || '',
      title: bucket.nameZh || bucket.className || t('未命名对象'),
      className: bucket.className || '',
      existing: Boolean(bucket.existing),
      /** 候选堆的「待定对象」：虚线圆，还没进本体（用户 2026-09-30：别再排一横条 chip）。 */
      pending: Boolean(bucket.pending),
      // 复合主键显示成 `表.字段1+字段2`
      identityLabel: bucket.identity
        ? `${bucket.identity.tableName}.${identityFieldsOfBucket(bucket).join('+')}`
        : '',
      newAttributeCount: (bucket.attributes || []).length,
      derivedCount: (bucket.attributes || []).filter(attribute => attribute.derived).length,
      existingAttributeCount: (bucket.existingAttributes || []).length,
      radius: visualRadius,
      layoutRadius,
      pills: layout.pills,
      collapsed: Boolean(layout.collapsed),
    }
  })
}

/**
 * 右侧世界：每个业务域一个圆，域圆里装对象圆，对象圆里装属性小气泡。
 * **域与对象的排布**交给 `layoutOntologyCircles`（关系图谱画布同一套 dagre 分层 + 圆重叠分离），
 * 这里只负责：把对象摊成节点、把域摊成 cluster、再把结果（绝对圆心/半径 + 绝对属性坐标）装回世界。
 * `edges` = 对象之间的关系（按 class_name 映射），有它布局才像关系图谱那样按关系分层。
 */
export function buildOntologyWorld({
  domains = [],
  buckets = [],
  collapsedDomains = [],
  collapsedObjects = [],
  edges = [],
  pillLayout = 'disc',
  /** 对象圆顶部名字带：DOM 星云 44 / 图谱渲染器 0（见 `OBJECT_TITLE_BAND_*` 注释） */
  objectTitleBand = OBJECT_TITLE_BAND_DOM,
  /** 行块纵向基准：图谱渲染器（圆内没名字）传 'center'，让上下余量平分 */
  objectAlignRows = 'top',
} = {}) {
  const collapsedSet = new Set(collapsedDomains || [])
  const plans = (domains || []).map(domain => {
    const collapsed = collapsedSet.has(domain.domainKey)
    return {
      domain,
      collapsed,
      items: domainObjectItems(
        domain,
        (buckets || []).filter(bucket => (bucket.domainKey || t('默认域')) === domain.domainKey),
        { collapsedObjects, pillLayout, titleBand: objectTitleBand, alignRows: objectAlignRows },
      ),
    }
  })

  const { clusters } = layoutOntologyCircles({
    clusters: plans.map(plan => ({
      key: plan.domain.domainKey,
      minRadius: DATASOURCE_MIN_RADIUS,
      nodes: plan.items.map(item => ({
        key: item.bucketKey,
        radius: item.radius,
        layoutRadius: item.layoutRadius,
      })),
    })),
    edges,
  })
  const clusterOf = new Map(clusters.map(cluster => [String(cluster.key), cluster]))

  const worldBubbles = plans.map(plan => {
    const cluster = clusterOf.get(String(plan.domain.domainKey))
    const cx = Math.round(cluster?.cx || 0)
    const cy = Math.round(cluster?.cy || 0)
    const radius = Math.round(cluster?.radius || DATASOURCE_MIN_RADIUS)
    const nodeOf = new Map((cluster?.nodes || []).map(node => [String(node.key), node]))
    const base = {
      key: `domain:${plan.domain.domainKey}`,
      kind: 'domain',
      domainKey: plan.domain.domainKey,
      title: plan.domain.nameZh || plan.domain.domainKey,
      objectCount: plan.items.length,
      collapsed: plan.collapsed,
      cx,
      cy,
      radius,
    }
    if (plan.collapsed) {
      // 折叠的域：只画域圆本身，对象全收起来（对象多了才一眼扫得完）；
      // 域圆里仍列出对象名（点名字＝展开这个域并定位到那个对象）
      return {
        ...base,
        collapsedObjects: plan.items.map(item => ({
          key: item.key,
          bucketKey: item.bucketKey,
          title: item.title,
          pending: Boolean(item.pending),
          attributeCount: item.newAttributeCount + item.existingAttributeCount,
        })),
        objects: [],
      }
    }
    return {
      ...base,
      collapsedObjects: [],
      objects: plan.items.map(item => {
        const node = nodeOf.get(String(item.bucketKey))
        const objectCx = Math.round(node ? node.cx : cx)
        const objectCy = Math.round(node ? node.cy : cy)
        return {
          ...item,
          cx: objectCx,
          cy: objectCy,
          pills: (item.pills || []).map(pill => ({
            ...pill,
            x: objectCx + pill.x,
            y: objectCy + pill.y,
          })),
        }
      }),
    }
  })

  const bounds = worldBubbles.reduce(
    (accumulator, bubble) => ({
      minX: Math.min(accumulator.minX, bubble.cx - bubble.radius),
      minY: Math.min(accumulator.minY, bubble.cy - bubble.radius),
      maxX: Math.max(accumulator.maxX, bubble.cx + bubble.radius),
      maxY: Math.max(accumulator.maxY, bubble.cy + bubble.radius),
    }),
    { minX: Infinity, minY: Infinity, maxX: -Infinity, maxY: -Infinity },
  )
  if (!worldBubbles.length) {
    bounds.minX = 0; bounds.minY = 0; bounds.maxX = 0; bounds.maxY = 0
  }
  bounds.worldRadius = Math.round(Math.max(
    0,
    ...worldBubbles.map(bubble => Math.hypot(
      bubble.cx - (bounds.minX + bounds.maxX) / 2,
      bubble.cy - (bounds.minY + bounds.maxY) / 2,
    ) + bubble.radius),
  ))
  return { domains: worldBubbles, bounds }
}

/**
 * 右侧可框选集合：域圆、对象圆、属性小气泡。 */
export function buildOntologySelectableRects(world) {
  const rects = []
  for (const domain of world?.domains || []) {
    rects.push({
      key: domain.key,
      kind: 'domain',
      domainKey: domain.domainKey,
      cx: domain.cx,
      cy: domain.cy,
      radius: domain.radius,
    })
    for (const object of domain.objects || []) {
      rects.push({
        key: object.key,
        kind: 'object',
        bucketKey: object.bucketKey,
        cx: object.cx,
        cy: object.cy,
        radius: object.radius,
      })
      for (const pill of object.pills || []) {
        rects.push({
          key: pill.key,
          kind: 'attribute',
          bucketKey: pill.bucketKey,
          x: pill.x,
          y: pill.y,
          width: pill.width,
          height: pill.height,
        })
      }
    }
  }
  return rects
}

/** 在右侧世界里按 key 找图形（双击放大 / 聚焦用）。 */
export function findOntologyShape(world, key = '') {
  const target = String(key || '')
  if (!target) return null
  for (const domain of world?.domains || []) {
    if (domain.key === target) return domain
    for (const object of domain.objects || []) {
      if (object.key === target) return object
      for (const pill of object.pills || []) {
        if (pill.key === target) return pill
      }
    }
  }
  return null
}

// ── 候选堆（用户 2026-09-30）：左侧点选攒一堆字段，确认后打包成新对象或迁进已有对象 ──
/** 源字段 → 对象属性槽位（左侧气泡、候选堆、拖拽落桶共用同一套，保证落库口径一致）。 */
export function buildAttributeRow(bucketKey, field = {}) {
  const sourceKey = `${field.datasourceId}:${field.tableName}:${field.fieldName}`
  const label = field.nameZh || field.fieldAlias || field.fieldName
  return {
    key: `${bucketKey}:${sourceKey}`,
    datasourceId: Number(field.datasourceId),
    datasourceName: field.datasourceName || '',
    tableName: field.tableName,
    fieldName: field.fieldName,
    fieldAlias: field.fieldAlias || '',
    fieldType: field.fieldType || '',
    isPrimaryKey: Boolean(field.isPrimaryKey),
    nameEn: field.fieldName,
    nameZh: label,
    dataType: field.fieldType || 'varchar',
    isNew: true,
  }
}

/** 派生属性槽位：来源仍是同一个源字段，但有 generation_spec（strategy=derived + 表达式）。 */
export function buildDerivedAttributeRow(bucketKey, field = {}, derived = {}) {
  const sourceKey = `${field.datasourceId}:${field.tableName}:${field.fieldName}`
  const nameEn = String(derived.nameEn || derived.nameZh || '').trim()
  const generationSpec = {
    strategy: 'derived',
    ...(String(derived.expression || '').trim() ? { expression: String(derived.expression).trim() } : {}),
    ...(String(derived.rule || '').trim() ? { rule: String(derived.rule).trim() } : {}),
    ...(derived.source ? { proposed_by: derived.source } : {}),
  }
  return {
    key: `${bucketKey}:${sourceKey}::${nameEn}`,
    datasourceId: Number(field.datasourceId),
    datasourceName: field.datasourceName || '',
    tableName: field.tableName,
    fieldName: field.fieldName,
    fieldAlias: field.fieldAlias || '',
    fieldType: derived.dataType || 'varchar',
    isPrimaryKey: false,
    nameEn,
    nameZh: derived.nameZh || nameEn,
    dataType: derived.dataType || 'varchar',
    derived: true,
    derivedFrom: sourceKey,
    generationSpec,
    rule: derived.rule || '',
    isNew: true,
  }
}

/**
 * 一个源字段 → 它的属性行（本体属性 + 已采纳的派生属性）。
 * 拖一个字段进对象时，它已经确认的派生属性一起进去，不用再拖一次。
 */
export function buildAttributeRows(bucketKey, field = {}) {
  const rows = [buildAttributeRow(bucketKey, field)]
  for (const derived of field.derivedAttributes || []) {
    if (!derived || derived.adopted === false) continue
    const nameZh = String(derived.nameZh || '').trim()
    if (!nameZh) continue
    rows.push(buildDerivedAttributeRow(bucketKey, field, derived))
  }
  return rows
}

/** 把选中项折算成候选堆里的条目（去重、保序；已标记忽略的字段不进堆）。 */
export function buildBasketItems({ selectionKeys = [], tables = [], ignoredFieldKeys = [] } = {}) {
  return expandSelectionToFields({ selectionKeys, tables, ignoredFieldKeys }).map(field => ({
    ...field,
    basketKey: `${field.datasourceId}:${field.tableName}:${field.fieldName}`,
  }))
}

/** 候选堆去重合并（把 items 并进 basket，或从 basket 里摘掉同源字段）。 */
export function mergeBasketItems(basket = [], items = [], { remove = false } = {}) {
  const wanted = new Set((items || []).map(item => item.basketKey || `${item.datasourceId}:${item.tableName}:${item.fieldName}`))
  if (!wanted.size) return basket
  if (remove) {
    return basket.filter(item => !wanted.has(item.basketKey || `${item.datasourceId}:${item.tableName}:${item.fieldName}`))
  }
  const seen = new Set(basket.map(item => item.basketKey))
  const next = [...basket]
  for (const item of items) {
    const key = item.basketKey || `${item.datasourceId}:${item.tableName}:${item.fieldName}`
    if (seen.has(key)) continue
    seen.add(key)
    next.push({ ...item, basketKey: key })
  }
  return next
}

/**
 * 把一批源字段**移动**到目标对象：先从其它对象里摘掉同源字段，再加进目标对象。
 * 这是「迁到某个已有对象里面」的语义（不是复制）——同一张表的字段不该同时挂在两个对象下。
 */
export function moveFieldsToBucket({ buckets = [], targetBucketKey = '', fields = [] } = {}) {
  const wanted = new Map((fields || []).map(field => [
    `${field.datasourceId}:${field.tableName}:${field.fieldName}`,
    field,
  ]))
  if (!wanted.size) return { buckets, moved: 0, removedFromOthers: 0 }
  let removedFromOthers = 0
  const next = (buckets || []).map(bucket => {
    if (bucket.key === targetBucketKey) return bucket
    const before = (bucket.attributes || []).length
    const kept = (bucket.attributes || []).filter(attribute => !wanted.has(
      `${attribute.datasourceId}:${attribute.tableName}:${attribute.fieldName}`,
    ))
    if (kept.length === before) return bucket
    removedFromOthers += before - kept.length
    return { ...bucket, attributes: kept }
  })
  const target = next.find(bucket => bucket.key === targetBucketKey)
  let moved = 0
  if (target) {
    const existing = new Set((target.attributes || []).map(attribute => (
      `${attribute.datasourceId}:${attribute.tableName}:${attribute.fieldName}`
    )))
    // 行级去重（不是字段级）：字段已经在对象里时，**新采纳的派生属性仍要补进去**——
    // 否则用户采纳了派生属性、再拖一次字段，什么都不会发生（踩过）。
    const existingRowKeys = new Set((target.attributes || []).map(attribute => attribute.key))
    const rows = []
    for (const [sourceKey, field] of wanted) {
      for (const row of buildAttributeRows(target.key, field)) {
        const isDerived = String(row.key).includes('::')
        if (existing.has(sourceKey) && !isDerived) continue
        if (existingRowKeys.has(row.key)) continue
        existingRowKeys.add(row.key)
        rows.push(row)
        moved += 1
      }
      existing.add(sourceKey)
    }
    if (rows.length) target.attributes = [...(target.attributes || []), ...rows]
  }
  return { buckets: [...next], moved, removedFromOthers }
}

// ── 用户「钉住」的气泡偏移（用户 2026-09-30：想挪一下位置方便选取，但不想破坏自动聚落）──
/**
 * 把用户手动挪动的偏移叠加到自动布局上。
 * 只做坐标平移、**不重新聚落**，所以可以每帧调用（拖动时实时跟手）；
 * 数据一变（表/字段/对象增减）自动聚落照旧，用户的偏移作为"个人偏好"叠加在上面。
 */
function shiftBounds(bounds, datasources = []) {
  return datasources.reduce((acc, bubble) => ({
    minX: Math.min(acc.minX, bubble.cx - bubble.radius),
    minY: Math.min(acc.minY, bubble.cy - bubble.radius),
    maxX: Math.max(acc.maxX, bubble.cx + bubble.radius),
    maxY: Math.max(acc.maxY, bubble.cy + bubble.radius),
  }), { minX: Infinity, minY: Infinity, maxX: -Infinity, maxY: -Infinity })
}

/** 左侧星云：ds / table / field 三级偏移会累加（挪数据来源=整源跟着走）。 */
export function applyPinnedOffsets(world, pins = {}) {
  const keys = Object.keys(pins || {})
  if (!keys.length || !world?.datasources) return world
  const datasources = world.datasources.map(datasource => {
    const dsShift = pins[datasource.key]
    const tables = (datasource.tables || []).map(table => {
      const tableShift = pins[table.key]
      const dx = (dsShift?.dx || 0) + (tableShift?.dx || 0)
      const dy = (dsShift?.dy || 0) + (tableShift?.dy || 0)
      const fields = (table.fields || []).map(field => {
        const fieldShift = pins[field.key]
        const fdx = dx + (fieldShift?.dx || 0)
        const fdy = dy + (fieldShift?.dy || 0)
        return (fdx || fdy) ? { ...field, x: field.x + fdx, y: field.y + fdy } : field
      })
      const moved = (dx || dy)
        ? { ...table, cx: table.cx + dx, cy: table.cy + dy, fields }
        : { ...table, fields }
      return moved
    })
    const movedDs = dsShift
      ? { ...datasource, cx: datasource.cx + dsShift.dx, cy: datasource.cy + dsShift.dy, tables }
      : { ...datasource, tables }
    return movedDs
  })
  return { ...world, datasources, bounds: shiftBounds(world.bounds, datasources) }
}

/** 右侧本体星云：domain / object / attribute 三级偏移累加。 */
export function applyPinnedOntologyOffsets(world, pins = {}) {
  const keys = Object.keys(pins || {})
  if (!keys.length || !world?.domains) return world
  const domains = world.domains.map(domain => {
    const domainShift = pins[domain.key]
    const objects = (domain.objects || []).map(object => {
      const objectShift = pins[object.key]
      const dx = (domainShift?.dx || 0) + (objectShift?.dx || 0)
      const dy = (domainShift?.dy || 0) + (objectShift?.dy || 0)
      const pills = (object.pills || []).map(pill => {
        const pillShift = pins[pill.key]
        const pdx = dx + (pillShift?.dx || 0)
        const pdy = dy + (pillShift?.dy || 0)
        return (pdx || pdy) ? { ...pill, x: pill.x + pdx, y: pill.y + pdy } : pill
      })
      return (dx || dy) ? { ...object, cx: object.cx + dx, cy: object.cy + dy, pills } : { ...object, pills }
    })
    return domainShift
      ? { ...domain, cx: domain.cx + domainShift.dx, cy: domain.cy + domainShift.dy, objects }
      : { ...domain, objects }
  })
  return { ...world, domains, bounds: shiftBounds(world.bounds, domains) }
}

















/**
 * 草稿桶按 `class_name` 去重合并（2026-10-19）。
 *
 * 背景：画布上同一个对象可能出现**两个桶**（`ent_*` 本体桶 + `bucket_*` 草稿桶，class_name 相同）。
 * 图谱按 class_name 去重成一个节点、覆盖层却按桶各画一份，点到的桶还取决于顺序 ⇒
 * 「编辑对象」可能落到草稿桶上（不走平台 PUT），身份表达式被改写成与本体不一致的口径，
 * 提交时被"身份 + 关系端点必须同批"的门禁整批拒写。
 *
 * 口径：**以本体桶为基**（有 `existing` 的优先），把重复桶的草稿属性/身份/来源并进去，删掉重复桶。
 * 身份规则优先取基桶（本体原样），重复桶的规则只在基桶没有时兜底 —— 避免把被改坏的表达式带上来。
 */
export function mergeDuplicateBucketsByClassName(buckets = []) {
  const groups = []
  const index = new Map()
  for (const bucket of buckets || []) {
    if (!bucket) continue
    const key = String(bucket.className || '').trim().toLowerCase()
    if (!key) {
      groups.push([bucket])
      continue
    }
    const hit = index.get(key)
    if (hit) hit.push(bucket)
    else {
      const list = [bucket]
      index.set(key, list)
      groups.push(list)
    }
  }
  const out = []
  for (const group of groups) {
    if (group.length === 1) {
      out.push(group[0])
      continue
    }
    const base = group.find(item => item?.existing) || group[0]
    const merged = { ...base }
    const attributes = []
    const attributeKeys = new Set()
    const existingAttributes = []
    const existingAttributeKeys = new Set()
    for (const bucket of [base, ...group.filter(item => item !== base)]) {
      for (const attribute of bucket.attributes || []) {
        const dedupeKey = [
          Number(attribute.datasourceId || 0),
          String(attribute.tableName || ''),
          String(attribute.fieldName || ''),
          attribute.derived ? String(attribute.nameEn || attribute.nameZh || '') : '',
        ].join(':')
        if (attributeKeys.has(dedupeKey)) continue
        attributeKeys.add(dedupeKey)
        attributes.push(attribute)
      }
      for (const attribute of bucket.existingAttributes || []) {
        const dedupeKey = String(attribute.key || attribute.fieldName || '')
        if (dedupeKey && existingAttributeKeys.has(dedupeKey)) continue
        if (dedupeKey) existingAttributeKeys.add(dedupeKey)
        existingAttributes.push(attribute)
      }
    }
    merged.attributes = attributes
    merged.existingAttributes = existingAttributes
    merged.existing = Boolean(base.existing || group.some(item => item?.existing))
    merged.pending = Boolean(base.pending)
    if (!merged.identity && group.some(item => item?.identity)) {
      merged.identity = group.find(item => item?.identity).identity
    }
    if ((!merged.identityRule || !Object.keys(merged.identityRule || {}).length)
      && group.some(item => item?.identityRule && Object.keys(item.identityRule || {}).length)) {
      merged.identityRule = group.find(item => item?.identityRule && Object.keys(item.identityRule || {}).length).identityRule
    }
    if (!Array.isArray(merged.sourceRefs) || !merged.sourceRefs.length) {
      const seen = new Set()
      merged.sourceRefs = group
        .flatMap(item => item?.sourceRefs || [])
        .filter((ref) => {
          const key = String(ref?.table_name || ref?.tableName || '')
          if (!key || seen.has(key)) return false
          seen.add(key)
          return true
        })
    }
    if (!merged.domainKey) merged.domainKey = group.find(item => item?.domainKey)?.domainKey
    out.push(merged)
  }
  return out
}


/**
 * 找到"已经代表这张源表"的桶（本体对象桶 / 早先的草稿桶），拖拽新建对象前必须先查它。
 *
 * 为什么需要（2026-10-19 根治重复桶）：本体对象桶的 `attributes` 是空的（属性都在
 * `existingAttributes`），旧判据只看草稿属性里的来源表 ⇒ 把已建过对象的表拖到空白处/业务域时
 * 查不到，于是建出同 class_name 的第二个桶：图谱画两份、点到的桶决定保存链路。
 */
export function findBucketBySourceTable(buckets = [], { datasourceId = 0, tableName = '' } = {}) {
  const wanted = String(tableName || '').trim()
  if (!wanted) return null
  const casefold = wanted.toLowerCase()
  const wantedDatasourceId = Number(datasourceId || 0)
  for (const bucket of buckets || []) {
    if (!bucket) continue
    if (String(bucket.className || '').trim().toLowerCase() === casefold) return bucket
    if (String(bucket.identity?.tableName || '').trim() === wanted) return bucket
    if ((bucket.sourceRefs || []).some(ref => (
      String(ref?.table_name || ref?.tableName || ref?.table || '').trim() === wanted
    ))) return bucket
    if ((bucket.attributes || []).some(attribute => (
      String(attribute.tableName || '').trim() === wanted
      && (!wantedDatasourceId || !attribute.datasourceId || Number(attribute.datasourceId) === wantedDatasourceId)
    ))) return bucket
  }
  return null
}

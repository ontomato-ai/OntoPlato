/**
 * 「分域结构是否变了」——决定局部刷新本体关系图谱时是否需要重算布局。
 *
 * 背景：关系图谱的语义布局是**按业务域分簇**的（`semanticRelationGraphLayout`：
 * `groupKey = 节点的 domain`，每个域一个锚点 + 若干环）。因此当业务域发生变化
 * （新建域、把对象改派到别的域、对象增删导致域成员变化）时，节点位置必须重算，
 * 否则画布上的域框会互相穿插/重叠，看起来「域变了但图谱没跟着变」。
 *
 * 而局部刷新（`renderGraph({relayout:false})`）原先只按「是否出现新的本体对象节点」
 * 决定要不要重排——分域变化既不会新增对象节点，也不改对象/关系条数，于是被漏掉：
 * 对象/关系写入会让画布涌现更新，业务域变化却不动。本模块把这条判据显式化。
 *
 * 判据刻意只看「结构」不看「配色/名称」：域改名或换色由重建图元直接生效，
 * 不需要（也不应该）重排整张图。
 */

const UNGROUPED = '__ungrouped__'

/**
 * @param {object} input
 * @param {Map<string,string>} input.previousAssignment 上一次渲染时 节点id → 分域key
 * @param {Map<string,string>} input.nextAssignment 本次的 节点id → 分域key
 * @param {Set<string>} input.previousFrameIds 上一次的域框节点 id（`domain:<key>`）
 * @param {Set<string>} input.nextFrameIds 本次的域框节点 id
 * @param {boolean} input.singleGroup 是否处于「整图单簇」模式（不显示域框）
 */
export function domainStructureChanged({
  previousAssignment,
  nextAssignment,
  previousFrameIds,
  nextFrameIds,
  singleGroup = false,
} = {}) {
  // 整图单簇布局时所有节点同属一组，分域只影响配色与筛选，重排没有意义
  if (singleGroup) return false
  const previous = previousAssignment instanceof Map ? previousAssignment : new Map()
  const next = nextAssignment instanceof Map ? nextAssignment : new Map()

  for (const [id, key] of next) {
    if (!previous.has(id)) continue // 新对象由「新增节点」判据负责重排
    if (String(previous.get(id) || '') !== String(key || '')) return true
  }
  // 对象从当前视图消失（被删除或不再属于当前筛选）同样要重算域框
  for (const id of previous.keys()) {
    if (!next.has(id)) return true
  }

  const previousFrames = previousFrameIds instanceof Set ? previousFrameIds : new Set()
  const nextFrames = nextFrameIds instanceof Set ? nextFrameIds : new Set()
  if (previousFrames.size !== nextFrames.size) return true
  for (const id of nextFrames) {
    if (!previousFrames.has(id)) return true
  }
  return false
}

export { UNGROUPED }

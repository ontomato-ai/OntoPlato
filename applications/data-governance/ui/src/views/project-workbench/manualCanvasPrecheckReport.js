import { h } from 'vue'
import { t } from '@/i18n'

/**
 * 写入前预检报告的**纯逻辑 + 渲染**（从 `WorkbenchManualModelingCanvas.vue` 拆出来，2026-10-10）。
 *
 * 为什么单独成文件：
 *  - 画布组件已经 1.4 万行，而"预检报告"是一段**输入输出确定**的纯逻辑（三份事实 → 一份人话报告），
 *    留下来只会让每次改动都在大文件里 grep；
 *  - 它同时被"画布右下角预检按钮"和"待裁决托盘"复用；
 *  - 拆出来之后可以写 node:test（见 `frontend/tests/manualCanvasPrecheckReport.test.js`）。
 *
 * 口径（用户 2026-10-10 七次反馈）：
 *  - **报告里不允许出现内部路径/内部术语**（`objects[1].attributes[11]`、`plan.skipped_attributes`、"编译器/落库/裁剪"）；
 *  - 每条必须回答"哪个对象、哪个字段、怎么修、点哪里去修"；
 *  - 后端跳过项**按原因聚合**（原来同一条"来源表不在建模范围内"会打印 8 遍且不说是哪张表）。
 */

/** 把消息里所有 `objects[i].attributes[j]` 换成"表.字段（中文名）"。 */
export function humanizeAttributePaths(text, attrs = []) {
  return String(text || '').replace(
    /objects\[(\d+)\]\.attributes\[(\d+)\]/g,
    (_, objectIndex, attrIndex) => attrs[Number(objectIndex)]?.[Number(attrIndex)] || t('第 {0} 个属性', [Number(attrIndex) + 1]),
  )
}

/**
 * 构建预检报告。
 * @param {object} input
 * @param {object} input.payload   提交 payload（`buildCanvasCommitPayload` 的结果，用来反解对象/属性名）
 * @param {object} input.preview   后端 preview 返回（`skipped_attributes` / `out_of_scope_tables` / `summary`）
 * @param {object} input.compile   编译器预览（`errors` / `warnings` / `apply_ready`）
 * @param {Array}  input.skipped   后端会跳过的项（已合并 skipped_attributes + out_of_scope_tables）
 * @param {Array}  input.localIssues 本地预检问题：`[{ bucketKey, objectName, level, text }]`
 * @param {boolean} input.canvasHumanConfirmed 画布提交会不会带 `human_confirmed=true`
 * @param {Function} input.onFocusObject 点「去这个对象」时回调：`(bucketKey, name) => void`
 * @param {Function} input.onOpenScope   点「打开建模范围」时回调
 */
export function buildPrecheckReport({
  payload,
  preview,
  compile,
  skipped = [],
  localIssues = [],
  canvasHumanConfirmed = false,
  onFocusObject = () => {},
  onOpenScope = () => {},
} = {}) {
  const objects = payload?.objects || []
  // 先把 `objects[i].attributes[j]` 的标签算好，供 humanizeAttributePaths 使用
  const attrLabels = objects.map((object) => (object.attributes || []).map((attr) => {
    const source = attr.source || {}
    const where = [source.table_name, source.field_name].filter(Boolean).join('.')
    const nameZh = String(attr.name_zh || '').trim()
    return [where || attr.name_en || '', nameZh && nameZh !== source.field_name ? `（${nameZh}）` : ''].filter(Boolean).join('')
  }))
  const objectLabel = (index) => {
    const item = objects[index]
    return item?.name_zh || item?.class_name || t('第 {0} 个对象', [Number(index) + 1])
  }
  const objectAction = (index) => {
    const key = objects[index]?.candidate_key
    if (!key) return null
    return { label: t('去这个对象'), run: () => onFocusObject(key, objectLabel(index)) }
  }

  // ① 必须先修：编译器错误 + 本地 error
  const mustFix = []
  for (const item of compile?.errors || []) {
    const path = String(item.path || '')
    const matched = /objects\[(\d+)\]\.attributes\[(\d+)\]/.exec(path)
    if (!matched) {
      mustFix.push({
        key: `ce:${path}:${item.message}`,
        title: t('{0}：{1}', [path || item.target || t('写入结构'), item.message || '']),
        fix: t('这条来自写入结构校验，按上面的位置去改。'),
      })
      continue
    }
    const objectIndex = Number(matched[1])
    const attrIndex = Number(matched[2])
    mustFix.push({
      key: `ce:${path}:${item.message}`,
      title: t('对象「{0}」里的属性「{1}」有问题', [objectLabel(objectIndex), attrLabels[objectIndex]?.[attrIndex] || '']),
      hint: humanizeAttributePaths(item.message || '', attrLabels),
      fix: t('同一个对象里不能有两个同名属性：把重复的那个从对象里删掉，或拖到别的对象去。'),
      action: objectAction(objectIndex),
    })
  }
  for (const issue of localIssues) {
    if (issue.level !== 'error') continue
    mustFix.push({
      key: `le:${issue.bucketKey}:${issue.text}`,
      title: t('对象「{0}」：{1}', [issue.objectName, issue.text]),
      fix: t('按这条提示调整这个对象的字段，再跑一次预检。'),
      action: { label: t('去这个对象'), run: () => onFocusObject(issue.bucketKey, issue.objectName) },
    })
  }

  // ② 会被跳过：按原因聚合 + 每类给样例
  const skipMap = new Map()
  for (const entry of skipped || []) {
    const reason = String(entry.reason || t('未说明原因')).trim()
    const table = String(entry.table_name || entry.table || entry.object || '').trim()
    const field = String(entry.name_en || entry.field_name || entry.column_name || '').trim()
    const label = [table, field].filter(Boolean).join('.') || String(entry.display_name || '').trim()
    const group = skipMap.get(reason) || { reason, labels: [] }
    if (label) group.labels.push(label)
    skipMap.set(reason, group)
  }
  const skippedGroups = [...skipMap.values()].map((group) => ({
    key: `skip:${group.reason}`,
    reason: group.reason,
    count: group.labels.length,
    samples: group.labels.slice(0, 6),
    more: Math.max(0, group.labels.length - 6),
    action: /范围/.test(group.reason) ? { label: t('打开建模范围'), run: () => onOpenScope() } : null,
  })).sort((a, b) => b.count - a.count)

  // ③ 提醒：本地 warn + 有名字的编译警告（`plan.*` 那些没名字的已被 ② 覆盖，丢掉）
  const remind = []
  for (const item of (compile?.warnings || [])) {
    const path = String(item.path || '')
    if (path.startsWith('plan.') || /skipped_attributes/.test(path)) continue
    // 画布路径在提交时带 `human_confirmed=true`，后端会为新建对象逐表补写边界决策
    // （`manual_modeling_canvas.py::_build_plan`）⇒ 这条编译警告对画布不成立。
    // 2026-10-10 走查实测：它曾以"提醒（不影响写入）"出现，而提交其实被写门禁整批拒绝。
    if (canvasHumanConfirmed && /W_OBJECT_BOUNDARY_DECISIONS_MISSING/.test(String(item.code || ''))) continue
    remind.push({
      key: `cw:${path}:${item.message}`,
      title: `${humanizeAttributePaths(path || item.target || '', attrLabels)}：${humanizeAttributePaths(item.message || '', attrLabels)}`,
      hint: t('不会挡住写入，但这一项会被忽略。'),
    })
  }
  for (const issue of localIssues) {
    if (issue.level !== 'warn') continue
    remind.push({
      key: `lw:${issue.bucketKey}:${issue.text}`,
      title: t('对象「{0}」：{1}', [issue.objectName, issue.text]),
      action: { label: t('去这个对象'), run: () => onFocusObject(issue.bucketKey, issue.objectName) },
    })
  }

  const writeInfo = {
    objectCount: Number(preview?.summary?.object_count || 0),
    attributeCount: Number(preview?.summary?.attribute_count || 0),
  }
  const skippedTotal = skippedGroups.reduce((sum, group) => sum + group.count, 0)
  return {
    ready: mustFix.length === 0,
    writeInfo,
    skippedTotal,
    mustFix,
    skippedGroups,
    remind,
    headline: mustFix.length
      ? t('还不能写入：下面 {0} 处必须先修（每条都写清了是哪个对象、哪个字段）', [mustFix.length])
      : (skippedTotal
        ? t('可以写入：{0} 个对象 / {1} 个属性会写进去；另有 {2} 项会被跳过（不会被写坏）', [writeInfo.objectCount, writeInfo.attributeCount, skippedTotal])
        : t('可以写入：{0} 个对象 / {1} 个属性会写进去；另有 {2} 处提醒', [writeInfo.objectCount, writeInfo.attributeCount, remind.length])),
  }
}

/** 渲染预检报告（给 `Modal.info({ content })` 用）。 */
export function renderPrecheckReport(report) {
  const block = (tone, title, count, children) => h('section', { class: `mmc-precheck-block is-${tone}` }, [
    h('div', { class: 'mmc-precheck-block-head' }, [h('b', null, title), h('span', null, t('{0} 项', [count]))]),
    ...children,
  ])
  const itemRow = (main, action) => h('div', { class: 'mmc-precheck-item' }, [
    h('div', { class: 'mmc-precheck-item-main' }, main),
    action ? h('button', { class: 'mmc-precheck-act', onClick: action.run }, action.label) : null,
  ])
  const nodes = [h('p', { class: `mmc-precheck-lead is-${report.ready ? 'ok' : 'bad'}` }, report.headline)]
  if (report.writeInfo.objectCount || report.writeInfo.attributeCount) {
    nodes.push(h('p', { class: 'mmc-precheck-sub' }, t('这次会写入：{0} 个对象 · {1} 个属性', [report.writeInfo.objectCount, report.writeInfo.attributeCount])))
  }
  if (report.mustFix.length) {
    nodes.push(block('error', t('必须先修'), report.mustFix.length, report.mustFix.map(item => itemRow([
      h('b', null, item.title),
      item.hint ? h('em', null, item.hint) : null,
      item.fix ? h('span', { class: 'mmc-precheck-item-fix' }, t('怎么修：{0}', [item.fix])) : null,
    ], item.action))))
  }
  if (report.skippedGroups.length) {
    nodes.push(block('warn', t('会被跳过（不会写坏，只是不写进去）'), report.skippedTotal, report.skippedGroups.map(group => itemRow([
      h('b', null, t('{0} 项：{1}', [group.count, group.reason])),
      group.samples.length ? h('em', null, `${group.samples.join('、')}${group.more ? t('、…等 {0} 项', [group.count]) : ''}`) : null,
    ], group.action))))
  }
  if (report.remind.length) {
    nodes.push(block('hint', t('提醒（不影响写入）'), report.remind.length, report.remind.map(item => itemRow([
      h('b', null, item.title),
      item.hint ? h('em', null, item.hint) : null,
    ], item.action))))
  }
  nodes.push(h('p', { class: 'mmc-precheck-foot' }, t('预检只是"体检"：它不会改任何东西。上面点「去这个对象」直接定位到画布上的那个圆，改完再点「写入本体」。')))
  return h('div', { class: 'mmc-precheck' }, nodes)
}

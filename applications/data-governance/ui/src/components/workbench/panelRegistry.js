/**
 * 右栏工作台的面板注册表（方案 §10.5/§10.6）。
 *
 * 约定：
 * - 面板是**视图**，不是路由页；只有注册过的 key 才能被菜单 / 深链 / 对话打开；
 * - 所有面板**单例**（D17）：同一 key 只允许一个标签，切换资源＝切换内容；
 * - `routeBacked` 的面板内容来自 `<router-view>`（本体模型、插件页），
 *   其余由注册表给出的组件渲染。
 */
import { t } from '@/i18n'
import { DATA_QUALITY_ASSESSMENT_ENABLED } from '@/utils/dataQualityAssessment.js'


/** 默认标签：现在的本体工作台（＝工作台减去步骤条）。
 *  注意（用户 2026-09-25）：默认标签也**可以关闭**，不是常驻——关掉最后一个标签时右栏整体收起。 */
export const DEFAULT_PANEL_KEY = 'ontology.model'

export const WORKBENCH_PANELS = Object.freeze([
  Object.freeze({
    key: 'ontology.model',
    title: t('本体模型'),
    layout: 'workbench',
    routeBacked: true,
    closable: true,
    defaultOpen: true,
    module: 'objects',
  }),
  Object.freeze({
    // 用户 2026-09-25：左栏「本体」组每个菜单各自一个右栏标签，
    // 不再在同一个标签里切模块。同一个工作台实例按 module 显示对应模块。
    key: 'ontology.data',
    title: t('数据来源'),
    layout: 'workbench',
    routeBacked: true,
    closable: true,
    module: 'data',
  }),
  Object.freeze({
    key: 'ontology.knowledge',
    title: t('知识资产'),
    layout: 'workbench',
    routeBacked: true,
    closable: true,
    module: 'knowledge',
  }),
  Object.freeze({
    key: 'ontology.analytics',
    title: t('问数语义'),
    layout: 'workbench',
    routeBacked: true,
    closable: true,
    module: 'analyticsSemantics',
  }),
  Object.freeze({
    key: 'sync.plugin',
    title: t('数据同步'),
    layout: 'full',
    routeBacked: true,
    closable: true,
  }),
  Object.freeze({
    key: 'skills.project',
    title: t('本项目 Skill'),
    layout: 'list-detail',
    routeBacked: false,
    closable: true,
  }),
  Object.freeze({
    // 复用既有的内联组件 WorkbenchDocumentLibrary（它本来就是面板形态，不是弹框）。
    key: 'files.library',
    title: t('资料库'),
    layout: 'list-detail',
    routeBacked: false,
    closable: true,
  }),
  ...(DATA_QUALITY_ASSESSMENT_ENABLED ? [Object.freeze({
    // 面板＝项目级质量总览（未处理/阻断/按数据来源分布）；报告明细与运行控制仍在
    // 既有 WorkbenchQualityCenterModal 里，面板只给它一个入口，避免两套口径。
    // 标题用「数据质量评估」（用户 2026-09-25：比"质量中心"更贴切）。
    key: 'quality.center',
    title: t('数据质量评估'),
    layout: 'list-detail',
    routeBacked: false,
    closable: true,
  })] : []),
  Object.freeze({
    // 任务中心（用户 2026-09-25）：原先是 TaskCenterPanel 浮层，现改为右栏标签。
    // 面板内含两个视图——**运行记录（执行记录）** 与 **定时任务**，功能不丢；
    // 它同时承担左栏底部「任务中心」入口的职责（那个入口已移除）。
    key: 'task.center',
    title: t('任务中心'),
    layout: 'list-detail',
    routeBacked: false,
    closable: true,
  }),
  // ── 用户 2026-09-30：**平台管理层下沉到项目右栏** ──────────────────────────────
  // 这些原先都是 /platform/* 下的独立整页（PlatformLayout + SystemSettings 各分区）。
  // 按用户口径全部改为**项目右栏标签**：从左下角用户头像菜单点开 → 右栏新增对应标签，
  // 组件直接复用原来的页面/分区组件，不再跳离项目详情页。
  // 顺序即菜单里的展示顺序（资产中心、监测中心 → 组织与权限…产品授权 → TOOL 列表）。
  Object.freeze({
    key: 'platform.assets',
    title: t('资产中心'),
    layout: 'full',
    routeBacked: false,
    closable: true,
  }),
  Object.freeze({
    key: 'platform.monitoring',
    title: t('监测中心'),
    layout: 'full',
    routeBacked: false,
    closable: true,
  }),
  Object.freeze({
    // 用户 2026-09-30：**邀请用户独立成项** —— 原来只藏在「组织与权限 → 注册邀请」页签里，
    // 用户要求开放出来、放进左下角用户菜单；面板内容与那个页签同一个组件（TrainingInvitePanel）。
    key: 'platform.invite',
    title: t('邀请用户'),
    layout: 'full',
    routeBacked: false,
    closable: true,
  }),
  Object.freeze({
    key: 'platform.org',
    title: t('组织与权限'),
    layout: 'full',
    routeBacked: false,
    closable: true,
  }),
  Object.freeze({
    key: 'platform.audit',
    title: t('审计管理'),
    layout: 'full',
    routeBacked: false,
    closable: true,
  }),
  Object.freeze({
    key: 'platform.logs',
    title: t('日志管理'),
    layout: 'full',
    routeBacked: false,
    closable: true,
  }),
  Object.freeze({
    key: 'platform.plugins',
    title: t('插件管理'),
    layout: 'full',
    routeBacked: false,
    closable: true,
  }),
  Object.freeze({
    key: 'platform.params',
    title: t('参数配置'),
    layout: 'full',
    routeBacked: false,
    closable: true,
  }),
  Object.freeze({
    key: 'platform.integration',
    title: t('集成密钥'),
    layout: 'full',
    routeBacked: false,
    closable: true,
  }),
  Object.freeze({
    key: 'platform.license',
    title: t('产品授权'),
    layout: 'full',
    routeBacked: false,
    closable: true,
  }),
  Object.freeze({
    // AI 治理中心按用户要求**只保留 TOOL 列表**展示（Skill/模型/记忆/审计/运行观测都不再单独出现）。
    key: 'platform.tools',
    title: t('AI 工具'),
    layout: 'full',
    routeBacked: false,
    closable: true,
  }),
  Object.freeze({
    // 用户 2026-09-30：**项目管理** —— 与原来的平台层「项目管理」页一致（权限/成员/编辑/归档），
    // 从右下角用户头像菜单打开，作为项目右栏标签承载（原页面的 UI 与能力原样复用）。
    key: 'platform.projects',
    title: t('项目管理'),
    layout: 'full',
    routeBacked: false,
    closable: true,
  }),
  Object.freeze({
    // 用户 2026-09-30：个人账户中心 / 帮助中心 —— 原来点菜单是**整页跳转**（离开项目外壳），
    // 现在同样改为**项目右栏标签**（与其它用户菜单入口一致）。
    key: 'user.account',
    title: t('账户'),
    layout: 'full',
    routeBacked: false,
    closable: true,
  }),
  Object.freeze({
    key: 'user.help',
    title: t('帮助中心'),
    layout: 'full',
    routeBacked: false,
    closable: true,
  }),
  Object.freeze({
    // 用户 2026-09-30：文件与回收站也改为**项目右栏标签**（原来是从用户菜单整页跳 /files）。
    key: 'user.files',
    title: t('文件与回收站'),
    layout: 'full',
    routeBacked: false,
    closable: true,
  }),
  Object.freeze({
    key: 'user.notifications',
    title: t('通知中心'),
    layout: 'full',
    routeBacked: false,
    closable: true,
  }),
  Object.freeze({
    // 用户 2026-09-30：**技能 + AI 工具 二合一**（顶部分段 TAB 切换，默认技能）。
    key: 'skills.tools',
    title: t('技能与工具'),
    layout: 'full',
    routeBacked: false,
    closable: true,
  }),
  Object.freeze({
    // 用户 2026-09-30：**安全与合规**（三员管理 / 等保）—— 全部开关默认关闭、可随时关回，
    // 面板内即为安全策略接口的读写界面。
    key: 'security.policy',
    title: t('安全与合规'),
    layout: 'full',
    routeBacked: false,
    closable: true,
  }),
  Object.freeze({
    // 用户 2026-09-30：大模型配置从系统设置移出 —— 入口在 AI 对话框发送按钮左侧（DSH 式模型切换器），
    // 点「大模型配置」即在右栏开这个标签（不再走 /platform/settings 的整页）。
    key: 'platform.llm',
    title: t('大模型配置'),
    layout: 'full',
    routeBacked: false,
    closable: true,
  }),
])

const PANEL_BY_KEY = new Map(WORKBENCH_PANELS.map(panel => [panel.key, panel]))

export function isKnownPanel(key) {
  return PANEL_BY_KEY.has(String(key || ''))
}

export function getPanelMeta(key) {
  return PANEL_BY_KEY.get(String(key || '')) || null
}

export function resolvePanelTitle(key) {
  return getPanelMeta(key)?.title || t('工作台')
}

/** 路由名 → 该路由在右栏占用的面板 key（决定标签高亮与标题）。 */
export const ROUTE_PANEL_MAP = Object.freeze({
  'project-workbench': 'ontology.model',
  'project-remote-plugin': 'sync.plugin',
})

/**
 * 该面板能否被当前路由渲染（右栏只有一个 `<router-view>`，必须判断归属）。
 *
 * 判断过窄（只看该路由的主面板）→ 数据来源/知识资产/问数语义这些**同路由**的模块标签
 * 打开后 router-view 被隐藏，右栏一片空白（2026-09-25 用户报的 BUG）；
 * 判断过宽（凡 routeBacked 都显示）→ 在插件页开着"数据来源"标签时，
 * router-view 会把插件页内容画在数据来源标签下。
 *
 * 规则：路由的主面板本身 ✓；与主面板同为 workbench 布局的兄弟模块 ✓
 * （本体四个模块共用 project-workbench 这一条路由，组件同一个、模块由 ?tab= 决定）。
 */
export function panelMatchesRoute(panelKey, routeName) {
  const key = String(panelKey || '')
  const primary = ROUTE_PANEL_MAP[String(routeName || '')]
  if (!primary) return false
  if (primary === key) return true
  const meta = getPanelMeta(key)
  const primaryMeta = getPanelMeta(primary)
  return Boolean(meta && primaryMeta && meta.layout === 'workbench' && primaryMeta.layout === 'workbench')
}

export function resolvePanelKeyFromRouteName(routeName) {
  return ROUTE_PANEL_MAP[String(routeName || '')] || DEFAULT_PANEL_KEY
}

/**
 * 收敛"已打开标签"：过滤未知 key、去重（单例）。
 * **允许为空**（用户 2026-09-25：没有常驻标签，全关掉就是空右栏）。
 * 未知 key 静默忽略并返回，交由调用方决定是否记录（方案 §10.7 边界）。
 */
export function clampOpenPanels(keys) {
  const seen = new Set()
  for (const raw of Array.isArray(keys) ? keys : []) {
    const key = String(raw || '').trim()
    if (!key || seen.has(key) || !isKnownPanel(key)) continue
    seen.add(key)
  }
  return [...seen]
}

/** 除默认标签外都可关闭；默认标签现在也可关闭（非常驻）。 */
export function isClosablePanel(key) {
  const meta = getPanelMeta(key)
  return Boolean(meta && meta.closable !== false)
}





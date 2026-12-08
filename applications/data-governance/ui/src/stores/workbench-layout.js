import { defineStore } from 'pinia'
import { ref } from 'vue'

// 用相对路径而不是 `@/` 别名：本模块被 node:test 直接 import，别名只有 Vite 能解析。
import { DEFAULT_PANEL_KEY, clampOpenPanels, isKnownPanel } from '../components/workbench/panelRegistry.js'

// The fused module shows one workbench at a time: the left menu is the switcher.
const singlePanel = import.meta.env.VITE_DATAGOV_SHELL === 'ontoplato'

/**
 * 项目内 AI 原生三栏工作台的布局状态（方案 §10.1/§10.7）。
 *
 * 三栏：A 左栏（项目切换 + 菜单 + 会话列表 + 底部入口）、B 中栏（AI 对话）、
 * C 右栏（标签页工作台）。本 store 只负责"栏宽 / 折叠 / 激活菜单"，不承载业务数据。
 *
 * 宽度规则（方案 §10.1，用户 2026-09-23 拍板）：
 * - 给右栏腾空间的手段是「折叠左栏 + 拖调对话内容宽度」，**不引入"最大化"开关**；
 * - `centerWidth` 是**对话内容列的宽度上限**（可拖调）；中栏本身永远占满剩余空间，
 *   内容居中显示（用户 2026-09-25）。
 */

export const SHELL_LAYOUT_STORAGE_PREFIX = 'project_shell_layout'

// 用户 2026-10-09：260 → 236。树内容约需 230px，原 260 让树右侧空出一大块（用户反馈「间距太宽」）。
export const SHELL_LEFT_DEFAULT = 236
export const SHELL_LEFT_MIN = 200
export const SHELL_LEFT_MAX = 380
/** 收起态宽度：96px（原 56px）。
 *  用户 2026-09-25：收起时顶栏的「返回 / 切换项目 / 展开左栏」三个按钮都要在，
 *  56px 放不下三个 32px 按钮，故加宽到 96px，让它们仍保持同一行、与另外两栏顶部对齐。 */
export const SHELL_LEFT_COLLAPSED = 72

/** 中栏（AI 对话）最小宽度：比 Tab 栏还窄就没有输入区可言了。 */
export const SHELL_CENTER_MIN = 320

/** 对话区宽度基准（**对话信息流**用）：与输入框同一条比例——
 *  信息流 = 基准，输入框 = 基准 + SHELL_CHAT_COMPOSER_EXTRA（稍宽一点）。
 *  默认值 1120（用户 2026-09-25：默认再宽一点，940 偏窄）。
 *  空白占位区不参与这条比例，各算各的（用户 2026-09-25）。 */
export const SHELL_CHAT_CONTENT_DEFAULT = 1120
export const SHELL_CHAT_CONTENT_MIN = 520
/** 上限 1840（用户 2026-09-25：最大宽度也要更宽，原 1600 太早封顶）。 */
export const SHELL_CHAT_CONTENT_MAX = 1840
/** 输入框比对话信息流宽出的量（用户 2026-09-25：输入框也再宽一点）。 */
export const SHELL_CHAT_COMPOSER_EXTRA = 80
/** 右栏完全关闭时给对话内容加的宽度增量（用户 2026-09-25：右栏关掉后对话要加宽）。 */
export const SHELL_CHAT_CONTENT_WIDE_DELTA = 320

/** 右栏默认宽度：工作台去掉模块导航条后仍需「资源树 + 画布」两侧并排，
 *  520px 会把画布挤成 ~120px 的一线天（真机测量过），故默认放宽到 720。 */
export const SHELL_RIGHT_DEFAULT = 720
export const SHELL_RIGHT_MIN = 360

/** 布局持久化版本：默认值变更后靠它把"老默认值"识别出来并迁移（见 migrateLegacyDefaults）。 */
export const SHELL_LAYOUT_VERSION = 3
/** 历史上发布过的右栏默认宽（520）。持久化里等于它的值＝用户没手动调过，应跟随新默认。 */
const LEGACY_RIGHT_DEFAULT = 520

/**
 * 老默认值迁移：持久化里存的若是"当年的默认值"，说明用户没自定义过，
 * 应升级到新默认；用户真正拖过的其它宽度一律尊重。
 * （2026-09-25 现象：默认 520→720 后，老用户 localStorage 里仍是 520，
 *   clamp 下限是 360 所以它合法存活，页面看起来"CSS 写着 520 却没改"。）
 */
export function migrateLegacyDefaults(raw) {
  const source = raw && typeof raw === 'object' ? raw : {}
  const version = Number(source.version) || 0
  if (version >= SHELL_LAYOUT_VERSION) return source
  const next = { ...source, version: SHELL_LAYOUT_VERSION }
  if (Number(source.rightWidth) === LEGACY_RIGHT_DEFAULT) next.rightWidth = SHELL_RIGHT_DEFAULT
  if (Number(source.leftWidth) === 400) next.leftWidth = SHELL_LEFT_DEFAULT
  // 用户 2026-10-09：同一机制 —— 没手动调过的旧默认 260 一并迁到新默认 236（手动拖宽的值不动）。
  if (Number(source.leftWidth) === 260) next.leftWidth = SHELL_LEFT_DEFAULT
  return next
}

export function getShellLayoutStorageKey(userId) {
  const suffix = userId === undefined || userId === null || userId === '' ? 'anon' : String(userId)
  return `${SHELL_LAYOUT_STORAGE_PREFIX}_${suffix}`
}

export function getShellLayoutDefault() {
  return {
    version: SHELL_LAYOUT_VERSION,
    leftVisible: true,
    leftWidth: SHELL_LEFT_DEFAULT,
    centerWidth: SHELL_CHAT_CONTENT_DEFAULT,
    rightVisible: true,
    rightWidth: SHELL_RIGHT_DEFAULT,
    activeMenuKey: '',
    // 右栏标签页（方案 §10.5/§10.7）：所有面板单例。
    // 用户 2026-09-29：**不再默认打开某个标签** —— 新项目/空白项目右栏从空开始（原来默认开「本体模型」，
    // 空项目里就是「TAB 写着本体模型、下面是空页」的错配）。空数组受支持（clampOpenPanels 允许为空、
    // resolveActivePanel 空列表返回空串）；点左栏任一模块会打开对应标签，深链（路由带面板）照旧打开。
    openPanels: [],
    activePanel: '',
  }
}

function clampNumber(value, min, max, fallback) {
  const numeric = Number(value)
  if (!Number.isFinite(numeric)) return fallback
  return Math.min(max, Math.max(min, Math.round(numeric)))
}

/**
 * 归一化任意来源的布局偏好（localStorage / 外部 patch）。
 * 越界值一律收敛到合法区间，坏数据回落到默认值——布局不该因为脏数据崩掉。
 */
export function clampShellLayout(raw) {
  const fallback = getShellLayoutDefault()
  // 完全没有布局数据（null / 字符串 / 数字）＝按默认布局，而不是"一个标签都没有"
  if (!raw || typeof raw !== 'object') return { ...fallback }
  const source = migrateLegacyDefaults(raw)
  // centerWidth＝对话内容列宽度上限（可拖调）：空值回落默认宽度，数字收敛到合法区间。
  // 注意不能直接丢给 clampNumber——它把 null 当 0（会一路收敛到下限）。
  const rawCenter = source.centerWidth
  const centerWidth = rawCenter === null || rawCenter === undefined || rawCenter === ''
    ? fallback.centerWidth
    : clampNumber(rawCenter, SHELL_CHAT_CONTENT_MIN, SHELL_CHAT_CONTENT_MAX, fallback.centerWidth)
  // 标签集合：**显式给了 openPanels 就尊重它**（包括空数组＝用户把所有标签都关了）；
  // 没给这个字段（老数据/部分 patch）才回落默认标签。
  const hasPanelsField = Object.prototype.hasOwnProperty.call(source, 'openPanels')
  const openPanels = hasPanelsField ? clampOpenPanels(source.openPanels) : [...fallback.openPanels]
  return {
    version: SHELL_LAYOUT_VERSION,
    leftVisible: typeof source.leftVisible === 'boolean' ? source.leftVisible : fallback.leftVisible,
    leftWidth: clampNumber(source.leftWidth, SHELL_LEFT_MIN, SHELL_LEFT_MAX, fallback.leftWidth),
    centerWidth,
    rightVisible: typeof source.rightVisible === 'boolean' ? source.rightVisible : fallback.rightVisible,
    rightWidth: clampNumber(
      source.rightWidth,
      SHELL_RIGHT_MIN,
      Number.MAX_SAFE_INTEGER,
      fallback.rightWidth,
    ),
    activeMenuKey: typeof source.activeMenuKey === 'string' ? source.activeMenuKey : fallback.activeMenuKey,
    openPanels,
    activePanel: resolveActivePanel(source.activePanel, openPanels),
  }
}

/** 激活标签必须落在已打开集合内；集合为空时没有激活标签（右栏随之收起）。 */
function resolveActivePanel(activePanel, openPanels) {
  const panels = clampOpenPanels(openPanels)
  if (!panels.length) return ''
  const key = String(activePanel || '').trim()
  if (key && isKnownPanel(key) && panels.includes(key)) return key
  // 回落到默认标签；默认标签不在列时用最后一个（关闭当前后落到相邻标签）
  return panels.includes(DEFAULT_PANEL_KEY) ? DEFAULT_PANEL_KEY : panels[panels.length - 1]
}

/** 中栏永远自适应占满剩余空间（用户 2026-09-25：右栏收起后中栏要占满）。
 *  `centerWidth` 是**上方内容区（消息/空态）的宽度上限**（可拖调），下发两个 CSS 变量：
 *  - --shell-chat-content-width  上方内容区宽度
 *  - --shell-chat-composer-width 输入框宽度（比上方再宽 SHELL_CHAT_COMPOSER_EXTRA）
 *  右栏完全关闭时两者一起 +SHELL_CHAT_CONTENT_WIDE_DELTA（把让出来的空间给对话）。
 *  用"加增量"而不是"取较大值"：否则收起状态下拖动分隔条会失效。 */
export function resolveShellCenterStyle(layout) {
  const normalized = clampShellLayout(layout)
  const base = normalized.centerWidth ?? SHELL_CHAT_CONTENT_DEFAULT
  const contentWidth = normalized.rightVisible
    ? base
    : Math.min(base + SHELL_CHAT_CONTENT_WIDE_DELTA, SHELL_CHAT_CONTENT_MAX)
  const composerWidth = Math.min(contentWidth + SHELL_CHAT_COMPOSER_EXTRA, SHELL_CHAT_CONTENT_MAX)
  return {
    flex: '1 1 auto',
    width: 'auto',
    minWidth: `${SHELL_CENTER_MIN}px`,
    '--shell-chat-content-width': `${contentWidth}px`,
    '--shell-chat-composer-width': `${composerWidth}px`,
  }
}

export const useWorkbenchLayoutStore = defineStore('workbench-layout', () => {
  const layout = ref(getShellLayoutDefault())
  const storageKey = ref(getShellLayoutStorageKey(null))
  // 占满是临时状态，不随布局偏好保存。
  const rightMaximized = ref(false)

  function initLayout(userId) {
    storageKey.value = getShellLayoutStorageKey(userId)
    try {
      const raw = localStorage.getItem(storageKey.value)
      const restored = raw ? clampShellLayout(JSON.parse(raw)) : getShellLayoutDefault()
      // One workbench at a time: keep the last module the reader used, but never
      // restore a multi-tab set the fused module no longer renders.
      if (singlePanel) {
        const active = isKnownPanel(restored.activePanel) ? restored.activePanel : DEFAULT_PANEL_KEY
        layout.value = { ...restored, openPanels: [active], activePanel: active, rightVisible: true }
      } else {
        layout.value = restored
      }
      // 迁移结果（老默认值 → 新默认值）要落盘，否则每次进页面都重算一遍、
      // 且用户看到的仍是旧宽度。
      persistLayout()
    } catch {
      layout.value = getShellLayoutDefault()
    }
  }

  function patchLayout(patch, options = {}) {
    const next = clampShellLayout({ ...layout.value, ...(patch || {}) })
    if (!next.rightVisible || !next.openPanels.length) rightMaximized.value = false
    layout.value = next
    if (options.persist !== false) persistLayout()
  }

  function persistLayout() {
    try {
      localStorage.setItem(storageKey.value, JSON.stringify(layout.value))
    } catch {
      // localStorage 在测试/隐私模式下可能不可用；布局不是关键路径，静默降级。
    }
  }

  function resetLayout() {
    layout.value = getShellLayoutDefault()
    persistLayout()
  }

  function toggleLeft(visible) {
    const next = typeof visible === 'boolean' ? visible : !layout.value.leftVisible
    patchLayout({ leftVisible: next })
  }

  function toggleRight(visible) {
    const next = typeof visible === 'boolean' ? visible : !layout.value.rightVisible
    patchLayout({ rightVisible: next })
  }

  /**
   * 右栏「占满页面」（用户 2026-09-25）：把左栏与中栏隐掉，右栏铺满整页；再点一次还原。
   * 只做会话内状态，不写进持久化布局——刷新后回到常规三栏，避免"打开就像丢了左栏和中栏"。
   */
  function toggleRightMaximized(next) {
    const target = typeof next === 'boolean' ? next : !rightMaximized.value
    if (target && !layout.value.openPanels.length) return
    if (target && !layout.value.rightVisible) patchLayout({ rightVisible: true })
    rightMaximized.value = target
  }

  function setLeftWidth(width) {
    patchLayout({ leftWidth: width })
  }

  function setCenterWidth(width) {
    patchLayout({ centerWidth: width })
  }

  function setRightWidth(width) {
    patchLayout({ rightWidth: width })
  }

  function setActiveMenuKey(key) {
    patchLayout({ activeMenuKey: String(key || '') }, { persist: false })
  }

  /** 打开（或激活）一个面板：单例语义——已在列则只切激活。
   *  右栏若已被关掉（最后一个标签关闭导致），打开面板时一并把它显示出来。 */
  function openPanel(key) {
    const next = String(key || '').trim()
    if (!isKnownPanel(next)) return
    if (singlePanel) {
      patchLayout({ openPanels: [next], activePanel: next, rightVisible: true })
      return
    }
    if (!layout.value.openPanels.includes(next)) {
      patchLayout({
        openPanels: [...layout.value.openPanels, next],
        activePanel: next,
        rightVisible: true,
      })
      return
    }
    patchLayout({ activePanel: next, rightVisible: true })
  }

  /** 关闭一个标签：任何标签都可关闭（用户 2026-09-25：没有常驻标签）。
   *  关闭当前激活项时落到相邻标签；一个都不剩则右栏整体收起。 */
  function closePanel(key) {
    const target = String(key || '').trim()
    if (!target) return
    const remaining = layout.value.openPanels.filter(item => item !== target)
    const fallback = remaining.includes(DEFAULT_PANEL_KEY)
      ? DEFAULT_PANEL_KEY
      : (remaining[remaining.length - 1] || '')
    patchLayout({
      openPanels: remaining,
      activePanel: layout.value.activePanel === target ? fallback : layout.value.activePanel,
      ...(remaining.length ? {} : { rightVisible: false }),
    })
  }

  /** 关闭其他：只留 keepKey。 */
  function closeOtherPanels(keepKey) {
    const keep = String(keepKey || '').trim()
    if (!keep || !isKnownPanel(keep)) return
    patchLayout({ openPanels: [keep], activePanel: keep })
  }

  /** 关闭所有：右栏随之收起。 */
  function closeAllPanels() {
    patchLayout({ openPanels: [], activePanel: '', rightVisible: false })
  }

  function setActivePanel(key) {
    openPanel(key)
  }

  return {
    layout,
    storageKey,
    initLayout,
    patchLayout,
    persistLayout,
    resetLayout,
    toggleLeft,
    toggleRight,
    rightMaximized,
    toggleRightMaximized,
    setLeftWidth,
    setCenterWidth,
    setRightWidth,
    setActiveMenuKey,
    openPanel,
    closePanel,
    closeOtherPanels,
    closeAllPanels,
    setActivePanel,
  }
})





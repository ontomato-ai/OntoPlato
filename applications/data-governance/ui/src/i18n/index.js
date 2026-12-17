/**
 * 多语言运行时（唯一入口）
 *
 * 用法：
 * - 模板里：`{{ $t('保存') }}` / `:title="$t('共 {0} 条', [total])"`
 * - 脚本里：`import { t } from '@/i18n'` 后 `t('保存')`
 * - 切换语言：`await setLocale('en')`（默认整页刷新，见下方说明）
 *
 * ## 关键口径
 *
 * 1. **key 就是简体中文原文**，zh-CN 不需要语言包；缺译文时回落到中文原文，
 *    所以漏翻只会「显示中文」，不会出现 `a.b.c` 这种裸 key。
 * 2. **自实现查找与插值，不经过任何消息编译器**（2026-10 定稿）。
 *    界面文案里天然会出现 `@`（引用资源）、`{`（JSON 示例）、`|` 等字符，
 *    而 vue-i18n 会把它们当语法：实测 `@ 本体对象：…` 直接抛
 *    "Invalid linked format"，`例如 {"a":1}` 抛 "Invalid token in placeholder"，
 *    `是 | 否` 只渲染出 `是`。多语言包是**数据**不是模板，因此运行时只做
 *    「整串精确查找 + `{0}`/`{name}` 插值」，行为完全可预期。
 *    代价是不支持复数语法（`one | other`），译文用中性措辞表达即可。
 * 3. 语言包按需懒加载；为了让模块级常量也能拿到正确语言，
 *    `src/bootstrap.js` 会**先加载语言包再动态引入 main.js**。
 * 4. **切换语言后整页刷新**：大量标签是模块级常量或在工具函数里缓存的中文，
 *    只改 locale 无法保证全部界面重绘；刷新是唯一可证明正确的做法。
 */
import { ref } from 'vue'
import { loadLocaleMessages } from './locales/index.js'
import {
  DEFAULT_LOCALE,
  FALLBACK_LOCALE,
  detectLocale,
  getLocaleMeta,
  normalizeLocale,
  writeStoredLocale,
} from './registry.js'

export {
  DEFAULT_LOCALE,
  FALLBACK_LOCALE,
  LOCALES,
  LOCALE_STORAGE_KEY,
  detectLocale,
  getLocaleMeta,
  isSupportedLocale,
  normalizeLocale,
  readStoredLocale,
  writeStoredLocale,
} from './registry.js'

/** 当前语言（响应式，便于同页切换时组件重绘） */
export const currentLocale = ref(detectLocale())

// 融合宿主切换语言时会写 app-locale；同源 iframe 收到 storage 事件后整页刷新，
// 让模块级常量文案也一起切换，避免只改一半。
if (typeof window !== 'undefined') {
  window.addEventListener('storage', event => {
    if (event.key !== 'app-locale' || !window.__DATAGOV_EMBED_CONTEXT__) return
    const next = normalizeLocale(event.newValue)
    if (next && next !== currentLocale.value) window.location.reload()
  })
}

/** 语言包：code -> { 中文原文: 译文 }，只放已加载的语言 */
const packs = new Map()

const PLACEHOLDER_PATTERN = /\{(\d+|[a-zA-Z_$][\w$]*)\}/g

/**
 * 插值：把 `{0}` / `{name}` 替换成参数。
 * 参数里没有对应键时**原样保留**，避免把文案里的普通花括号吃掉。
 * @param {string} message
 * @param {Array|Object} [params]
 */
export function interpolate(message, params) {
  if (params === null || params === undefined) return message
  return String(message).replace(PLACEHOLDER_PATTERN, (match, name) => {
    if (Array.isArray(params)) {
      const index = Number(name)
      return Number.isInteger(index) && index >= 0 && index < params.length
        ? String(params[index])
        : match
    }
    if (typeof params === 'object' && Object.prototype.hasOwnProperty.call(params, name)) {
      return String(params[name])
    }
    return match
  })
}

/** 按「当前语言 → 兜底语言 → 原文」的顺序查找译文 */
function resolveMessage(key) {
  const pack = packs.get(currentLocale.value)
  if (pack && Object.prototype.hasOwnProperty.call(pack, key)) return pack[key]
  const fallbackPack = packs.get(FALLBACK_LOCALE)
  if (fallbackPack && Object.prototype.hasOwnProperty.call(fallbackPack, key)) return fallbackPack[key]
  return null
}

/**
 * 翻译函数。可在任何地方调用（含 store / 工具函数 / 非组件模块）。
 * @param {string} key 简体中文原文
 * @param {Array|Object} [params] 插值参数
 */
export function t(key, params) {
  if (key === null || key === undefined) return ''
  if (typeof key !== 'string') return String(key)
  const message = resolveMessage(key)
  return interpolate(message === null ? key : message, params)
}

/** 当前生效语言 code */
export function getActiveLocale() {
  return currentLocale.value
}

/** 当前语言的 Intl 标记，用于日期/数字格式化 */
export function getIntlLocale() {
  return getLocaleMeta(currentLocale.value).intl
}

/** 当前 Ant Design Vue 的 locale 包名（如 zh_CN / en_US） */
export function getAntdLocaleName() {
  return getLocaleMeta(currentLocale.value).antd
}

/**
 * html lang 与浏览器标签标题同步。
 *
 * 标题也是用户可见界面：`index.html` 里写死的是简体默认值，
 * 这里在语言包就绪后按当前语言覆盖（启动前的兜底标题由
 * `public/browser-compatibility.js` 的内联字典负责，两处译文由 check.mjs 核对）。
 */
export function applyDocumentLocale(code) {
  if (typeof document === 'undefined') return
  document.documentElement.setAttribute('lang', getLocaleMeta(code).htmlLang)
  document.title = t('智能数据治理平台')
}

/**
 * 加载某语言的语言包（不切换、不刷新）。
 * @returns {Promise<Record<string, string>>}
 */
export async function loadLocale(code) {
  const normalized = normalizeLocale(code) || DEFAULT_LOCALE
  const messages = await loadLocaleMessages(normalized)
  packs.set(normalized, messages)
  return messages
}

/** 语言包是否已加载（工具/测试用） */
export function isLocaleLoaded(code) {
  return packs.has(normalizeLocale(code) || DEFAULT_LOCALE)
}

/** 已加载语言的文案表（只读用途，工具/测试用） */
export function getLoadedMessages(code) {
  return packs.get(normalizeLocale(code) || DEFAULT_LOCALE) || {}
}

/**
 * 切换语言：加载语言包 → 更新响应式 locale → 持久化 → 同步 html lang → 可选整页刷新。
 * @param {string} code 目标语言
 * @param {{ reload?: boolean }} [options]
 */
export async function setLocale(code, options = {}) {
  const { reload = true } = options
  const normalized = normalizeLocale(code)
  if (!normalized) return getActiveLocale()
  await loadLocale(normalized)
  currentLocale.value = normalized
  writeStoredLocale(normalized)
  applyDocumentLocale(normalized)
  if (reload && typeof window !== 'undefined') {
    window.location.reload()
  }
  return normalized
}

/**
 * 应用启动时预热当前语言（必须在任何业务模块被求值之前完成，
 * 因为大量模块级常量会调用 `t()`；入口见 `src/bootstrap.js`）。
 */
export async function setupI18n() {
  const initial = getActiveLocale()
  await loadLocale(initial)
  applyDocumentLocale(initial)
  return initial
}

/** 安装到 Vue 应用：注册 $t 全局属性 */
export function installI18n(app) {
  app.config.globalProperties.$t = t
  app.config.globalProperties.$i18nLocale = getActiveLocale
  return app
}

/**
 * 语言注册表（多语言体系的事实源）
 *
 * 设计口径（2026-10 建立，后续迭代请遵守）：
 * 1. **文案 key 就是简体中文原文**：`t('保存')`、`t('已选 {0} 项', [n])`。
 *    好处是新增界面文案不需要先起 key、不用维护 key↔中文的映射，
 *    因此可以持续迭代；zh-CN 无需语言包（找不到译文时直接回落到 key 本身）。
 * 2. 每种语言一个目录 `locales/<code>/`，内含若干按域拆分的 JSON；
 *    新增语言只需在 `LOCALES` 里加一条 + 建目录 + 跑 `npm run i18n:sync`。
 * 3. 语言元数据（原生名、Ant Design Vue locale、dayjs locale、html lang）都在这里，
 *    不要在业务代码里再散落一份。
 */

import { browserStorage } from '../utils/browserStorage.js'

/** localStorage 中保存用户语言选择的键 */
export const LOCALE_STORAGE_KEY = 'app_locale'

/** 简体中文是文案原文语言，也是兜底语言 */
export const FALLBACK_LOCALE = 'zh-CN'

export const DEFAULT_LOCALE = 'zh-CN'

/**
 * 已内置的语言。code 使用 BCP-47 风格。
 * label 用该语言的母语写法（语言切换菜单里显示母语，用户才找得到自己的语言）。
 */
export const LOCALES = [
  {
    code: 'zh-CN',
    label: '简体',
    englishLabel: 'Simplified',
    htmlLang: 'zh-CN',
    antd: 'zh_CN',
    dayjs: 'zh-cn',
    intl: 'zh-CN',
  },
  {
    code: 'zh-TW',
    label: '繁体',
    englishLabel: 'Traditional',
    htmlLang: 'zh-Hant-TW',
    antd: 'zh_TW',
    dayjs: 'zh-tw',
    intl: 'zh-TW',
  },
  {
    code: 'en',
    label: 'English',
    englishLabel: 'English',
    htmlLang: 'en',
    antd: 'en_US',
    dayjs: 'en',
    intl: 'en',
  },
  {
    code: 'fr',
    label: 'Français',
    englishLabel: 'French',
    htmlLang: 'fr',
    antd: 'fr_FR',
    dayjs: 'fr',
    intl: 'fr',
  },
  {
    code: 'ja',
    label: '日本語',
    englishLabel: 'Japanese',
    htmlLang: 'ja',
    antd: 'ja_JP',
    dayjs: 'ja',
    intl: 'ja',
  },
  {
    code: 'de',
    label: 'Deutsch',
    englishLabel: 'German',
    htmlLang: 'de',
    antd: 'de_DE',
    dayjs: 'de',
    intl: 'de',
  },
]

const LOCALE_INDEX = new Map(LOCALES.map(item => [item.code, item]))

/** 语言别名 → 内置 code（浏览器/历史数据可能给出 zh-Hans、zh_CN、en-US 等写法） */
const LOCALE_ALIASES = {
  'zh': 'zh-CN',
  'zh-cn': 'zh-CN',
  'zh-hans': 'zh-CN',
  'zh-hans-cn': 'zh-CN',
  'zh-sg': 'zh-CN',
  'zh_cn': 'zh-CN',
  'zh-tw': 'zh-TW',
  'zh-hant': 'zh-TW',
  'zh-hk': 'zh-TW',
  'zh-mo': 'zh-TW',
  'zh_hk': 'zh-TW',
  'zh_tw': 'zh-TW',
  'en-us': 'en',
  'en-gb': 'en',
  'en_us': 'en',
  'fr-fr': 'fr',
  'fr_fr': 'fr',
  'ja-jp': 'ja',
  'ja_jp': 'ja',
  'de-de': 'de',
  'de_de': 'de',
}

/** 把任意语言标记规范化成内置 code；无法识别时返回 null */
export function normalizeLocale(value) {
  if (!value) return null
  const raw = String(value).trim()
  if (!raw) return null
  if (LOCALE_INDEX.has(raw)) return raw
  const lower = raw.toLowerCase()
  if (LOCALE_INDEX.has(lower)) return lower
  if (LOCALE_ALIASES[lower]) return LOCALE_ALIASES[lower]
  const primary = lower.split(/[-_]/)[0]
  if (LOCALE_INDEX.has(primary)) return primary
  if (LOCALE_ALIASES[primary]) return LOCALE_ALIASES[primary]
  return null
}

export function getLocaleMeta(code) {
  return LOCALE_INDEX.get(normalizeLocale(code) || DEFAULT_LOCALE) || LOCALE_INDEX.get(DEFAULT_LOCALE)
}

export function isSupportedLocale(code) {
  return Boolean(normalizeLocale(code))
}

/** 读取持久化的语言选择 */
export function readStoredLocale(storage) {
  const store = storage || browserStorage
  if (!store) return null
  try {
    return normalizeLocale(store.getItem(LOCALE_STORAGE_KEY))
  } catch {
    return null
  }
}

export function writeStoredLocale(code, storage) {
  const store = storage || browserStorage
  if (!store) return
  try {
    store.setItem(LOCALE_STORAGE_KEY, normalizeLocale(code) || DEFAULT_LOCALE)
  } catch {
    /* 隐私模式等场景忽略写入失败 */
  }
}

/**
 * 探测初始语言：显式选择 > 浏览器语言 > 默认语言。
 * 注意：不读取后端用户配置，语言属于本机偏好（与用户中心解耦）。
 */
export function detectLocale() {
  // 融合宿主：平台的语言键（app-locale）优先，保证切换平台语言时治理界面跟随。
  try {
    const embedded = typeof window !== 'undefined' && !!window.__DATAGOV_EMBED_CONTEXT__
    const hostLocale = embedded ? normalizeLocale(browserStorage?.getItem('app-locale')) : null
    if (hostLocale) return hostLocale
  } catch {
    /* 读取宿主语言失败时按本应用偏好继续 */
  }
  const stored = readStoredLocale()
  if (stored) return stored
  if (typeof navigator !== 'undefined') {
    const candidates = Array.isArray(navigator.languages) && navigator.languages.length
      ? navigator.languages
      : [navigator.language]
    for (const candidate of candidates) {
      const matched = normalizeLocale(candidate)
      if (matched) return matched
    }
  }
  return DEFAULT_LOCALE
}

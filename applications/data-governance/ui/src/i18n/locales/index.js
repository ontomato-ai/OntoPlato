/**
 * 语言包加载器：按需（懒加载）拉取某个语言的文案。
 *
 * 每个语言目录下的 JSON 会被 `import.meta.glob` 自动收集并拍平成一张扁表
 * （key = 简体中文原文，value = 该语言的译文）。
 * 新增语言目录或新增域文件都不需要改这里，只要目录存在即可。
 */

const localeLoaders = {
  'zh-CN': () => import('./zh-CN/index.js'),
  'zh-TW': () => import('./zh-TW/index.js'),
  en: () => import('./en/index.js'),
  fr: () => import('./fr/index.js'),
  ja: () => import('./ja/index.js'),
  de: () => import('./de/index.js'),
}

/** 已加载的语言包缓存：code -> messages */
const loadedMessages = new Map()

/** 供工具链/测试读取的语言清单 */
export function supportedLocaleCodes() {
  return Object.keys(localeLoaders)
}

/**
 * 加载（或取缓存）某语言的文案表。
 * 语言不存在时返回空表，此时所有文案都会回落到中文原文。
 */
export async function loadLocaleMessages(code) {
  if (loadedMessages.has(code)) return loadedMessages.get(code)
  const loader = localeLoaders[code]
  let messages = {}
  if (loader) {
    try {
      const mod = await loader()
      messages = mod?.default && typeof mod.default === 'object' ? mod.default : {}
    } catch (error) {
      console.error(`[i18n] 语言包加载失败：${code}`, error)
      messages = {}
    }
  }
  loadedMessages.set(code, messages)
  return messages
}

/** 清空缓存（测试或热更新场景使用） */
export function clearLocaleCache() {
  loadedMessages.clear()
}

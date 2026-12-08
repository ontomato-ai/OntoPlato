/**
 * UI 组件库（Ant Design Vue + dayjs）的语言联动。
 *
 * Ant Design Vue 默认是英文（en_US），不挂 ConfigProvider 时中文用户看到的
 * 「暂无数据 / 页 / 条」等内置文案其实是英文。这里按当前语言动态加载对应的
 * locale 包，由 App.vue 的 `<a-config-provider :locale>` 消费。
 */
import { shallowRef } from 'vue'
import { getLocaleMeta } from './registry.js'

/** 当前 Ant Design Vue locale 对象（挂到 ConfigProvider 上） */
export const antdLocale = shallowRef(null)

const antdLoaders = {
  'zh-CN': () => import('ant-design-vue/es/locale/zh_CN'),
  'zh-TW': () => import('ant-design-vue/es/locale/zh_TW'),
  en: () => import('ant-design-vue/es/locale/en_US'),
  fr: () => import('ant-design-vue/es/locale/fr_FR'),
  ja: () => import('ant-design-vue/es/locale/ja_JP'),
  de: () => import('ant-design-vue/es/locale/de_DE'),
}

const dayjsLoaders = {
  'zh-CN': () => import('dayjs/locale/zh-cn'),
  'zh-TW': () => import('dayjs/locale/zh-tw'),
  en: () => import('dayjs/locale/en'),
  fr: () => import('dayjs/locale/fr'),
  ja: () => import('dayjs/locale/ja'),
  de: () => import('dayjs/locale/de'),
}

/**
 * 加载并应用某个语言的 UI 组件库语言包。
 * 失败时不抛错：界面文案仍是可用的，只是组件库内置文案回落英文。
 */
export async function applyUiLocale(code) {
  const meta = getLocaleMeta(code)
  const antdLoader = antdLoaders[meta.code]
  if (antdLoader) {
    try {
      const mod = await antdLoader()
      antdLocale.value = mod.default || mod
    } catch (error) {
      console.error(`[i18n] Ant Design Vue 语言包加载失败：${meta.code}`, error)
    }
  }
  const dayjsLoader = dayjsLoaders[meta.code]
  if (dayjsLoader) {
    try {
      const dayjs = (await import('dayjs')).default
      await dayjsLoader()
      dayjs.locale(meta.dayjs)
    } catch (error) {
      console.error(`[i18n] dayjs 语言包加载失败：${meta.code}`, error)
    }
  }
}

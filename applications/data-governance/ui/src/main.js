import { createApp } from 'vue'
import Antd from 'ant-design-vue'
import App from './App.vue'
import router from './router'
import pinia from './stores'
import { installI18n } from './i18n'
import { configureGlobalFeedback } from './utils/globalFeedback'
import { installBrowserDiagnostics } from './utils/browserDiagnostics'
import 'ant-design-vue/dist/reset.css'
import './styles/global.css'
import './styles/ai-markdown.css'

/**
 * 挂载应用。
 *
 * 注意：本模块由 `bootstrap.js` 在语言包就绪之后动态导入，
 * 因此这里的模块级代码与它引入的所有模块都可以安全地同步使用 `@/i18n`。
 */
export function mountApp() {
  const app = createApp(App)

  configureGlobalFeedback()

  installI18n(app)
  app.use(Antd)
  app.use(router)
  app.use(pinia)

  installBrowserDiagnostics(app)
  app.mount('#app')
  return app
}

export default mountApp

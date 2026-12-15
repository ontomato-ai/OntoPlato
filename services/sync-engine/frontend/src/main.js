import { createApp } from 'vue'
import { createPinia } from 'pinia'
import Antd from 'ant-design-vue'
import 'ant-design-vue/dist/reset.css'
// 系统主题层（色板变量 + antd 兜底覆盖）：必须在 antd reset.css 之后引入。
import './styles/theme.css'
import App from './App.vue'
import router from './router'
import { configureGlobalFeedback } from './utils/globalFeedback.js'

configureGlobalFeedback()

createApp(App)
  .use(createPinia())
  .use(router)
  .use(Antd)
  .mount('#app')

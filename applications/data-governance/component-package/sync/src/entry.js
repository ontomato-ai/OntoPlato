import { createApp, defineComponent, h, inject, onBeforeUnmount, onMounted, ref } from 'vue'
import { createPinia } from 'pinia'
import { createMemoryHistory, createRouter, RouterView } from 'vue-router'
import {
  Alert, Button, Collapse, CollapsePanel, Drawer, Empty, Input, InputSearch, Modal,
  Pagination, Popconfirm, Progress, Select, Spin, Table, TabPane, Tabs, Tag, Tooltip,
} from 'ant-design-vue'
import ResetCss from 'ant-design-vue/dist/reset.css?inline'
import ThemeCss from '@/styles/theme.css?inline'
import SyncRunsV2 from '@/views/v2/SyncRunsV2.vue'
import StartSyncV2 from '@/views/v2/StartSyncV2.vue'
import SyncWizardV2 from '@/views/v2/SyncWizardV2.vue'
import { useProjectStore } from '@/stores/project'
import { clearSyncRequestOps, setSyncRequestOps } from './bridge.js'

// Replaced at build time with every CSS asset emitted by Vite (the original
// scoped styles of the sync Vue components).
const EMITTED_STYLES = '__GEWU_SYNC_STYLES_PLACEHOLDER__'

const HOST_STYLES = `
.gewu-data-sync-root { display: flex; flex-direction: column; flex: 1 1 auto; min-height: 0; height: 100%; }
.gewu-data-sync-host { flex: 1 1 auto; min-height: 0; overflow: auto; padding-top: 4px; }
.gewu-data-sync-error { margin: 16px; padding: 12px 16px; border-radius: 8px; background: #fef2f2; color: #b91c1c; font-size: 13px; }
.gewu-data-sync-nav { display: flex; align-items: center; gap: 3px; margin: 12px 16px 0; width: fit-content; max-width: calc(100% - 32px); padding: 3px; overflow-x: auto; border: 1px solid #e8ecf3; border-radius: 12px; background: #ffffff; }
.gewu-data-sync-nav button { display: inline-flex; align-items: center; justify-content: center; height: 32px; padding: 0 14px; border: 0; border-radius: 9px; background: transparent; color: #64748b; font-size: 12.5px; white-space: nowrap; cursor: pointer; }
.gewu-data-sync-nav button:hover { color: #1f2937; background: #f5f6fa; }
.gewu-data-sync-nav button.active { color: #4338ca; background: #eef2ff; font-weight: 600; }
`

const ANTD_COMPONENTS = [
  Alert, Button, Collapse, CollapsePanel, Drawer, Empty, Input, InputSearch, Modal,
  Pagination, Popconfirm, Progress, Select, Spin, Table, TabPane, Tabs, Tag, Tooltip,
]

function installAntdComponents(app) {
  // Register only the antd components the bundled original views use. The full
  // ant-design-vue plugin also pulls Upload/file-saver, whose XHR download code
  // is rejected by the domain-component direct-API check.
  for (const component of ANTD_COMPONENTS) {
    if (!component) continue
    if (typeof component.install === 'function') app.use(component)
    else if (component.name) app.component(component.name, component)
  }
}

// Deep links from the platform hash route (for example a batch detail address
// with ?batch_id=12) seed the memory router; the drawer can then be reloaded.
function readInitialRouteQuery() {
  try {
    const hash = window.location.hash || ''
    const question = hash.indexOf('?')
    const params = new URLSearchParams(question >= 0 ? hash.slice(question + 1) : window.location.search)
    const query = {}
    for (const key of ['batch_id', 'run']) {
      const value = params.get(key)
      if (value) query[key] = value
    }
    return query
  } catch {
    return {}
  }
}

export default defineComponent({
  name: 'GewuDataSync',
  setup() {
    const host = ref(null)
    const error = ref('')
    const activePath = ref('/runs')
    const ops = inject('gewu.dataSync.ops.v1', null)
    let inner = null
    let activeOps = null
    let router = null

    function go(path) {
      if (router) router.push(path).catch(() => {})
    }

    onMounted(async () => {
      try {
        if (!ops) throw new Error('缺少格物数据同步上下文')
        await ops.ensure()
        const projectId = Number(ops.projectId() || 0)
        if (!projectId) throw new Error('当前账号没有可访问的数据治理项目')
        activeOps = ops
        setSyncRequestOps(ops)
        const pinia = createPinia()
        router = createRouter({
          history: createMemoryHistory(),
          routes: [
            { path: '/runs', component: SyncRunsV2 },
            { path: '/start', component: StartSyncV2 },
            { path: '/start/data', component: { render: () => h(SyncWizardV2, { mode: 'data' }) } },
            { path: '/:pathMatch(.*)*', redirect: '/runs' },
          ],
        })
        router.afterEach((to) => { activePath.value = to.path })
        await router.push({ path: '/runs', query: readInitialRouteQuery() })
        await router.isReady()
        inner = createApp({ name: 'GewuDataSyncRuntime', render: () => h(RouterView) })
        inner.use(pinia)
        inner.use(router)
        installAntdComponents(inner)
        useProjectStore(pinia).setCurrentProject(projectId)
        inner.mount(host.value)
      } catch (cause) {
        error.value = cause?.message || '数据同步加载失败'
      }
    })

    onBeforeUnmount(() => {
      if (inner) {
        inner.unmount()
        inner = null
      }
      router = null
      clearSyncRequestOps(activeOps)
      activeOps = null
    })

    return {
      host,
      error,
      activePath,
      go,
      originalStyles: `${EMITTED_STYLES}${HOST_STYLES}${ResetCss}${ThemeCss}`,
    }
  },
})

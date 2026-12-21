import { createApp, defineComponent, h, nextTick, onBeforeUnmount, onMounted, ref } from 'vue'
import { createPinia } from 'pinia'
import { createMemoryHistory, createRouter, RouterView } from 'vue-router'
import { useMember, useMemberOperation, useMemberParam } from '@ontomato/sdk/panel'
import {
  Alert, Button, Collapse, CollapsePanel, Drawer, Empty, Input, InputSearch, Modal,
  Checkbox, Form, FormItem, InputNumber, InputPassword, Radio, RadioButton, RadioGroup,
  Space, Steps, Switch, Textarea, message,
  Pagination, Popconfirm, Progress, Select, Spin, Table, TabPane, Tabs, Tag, Tooltip,
} from 'ant-design-vue'
import ResetCss from 'ant-design-vue/dist/reset.css?inline'
import ThemeCss from '@/styles/theme.css?inline'
import SyncRunsV2 from '@/views/v2/SyncRunsV2.vue'
import StartSyncV2 from '@/views/v2/StartSyncV2.vue'
import SyncWizardV2 from '@/views/v2/SyncWizardV2.vue'
import { useProjectStore } from '@/stores/project'
import { clearSyncPlatformBridge, setSyncPlatformBridge } from './bridge.js'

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
  Checkbox, Form, FormItem, InputNumber, InputPassword, Radio, RadioButton, RadioGroup,
  Space, Steps, Switch, Textarea,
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
    const runsWarning = ref('')
    const targetWarning = ref('')
    const member = useMember()
    const batchTarget = useMemberParam('batchTarget')
    const targetParam = useMemberParam('target')
    const deleteRecord = useMemberOperation('deleteRecord')
    const createRecord = useMemberOperation('createRecord')
    const cancelRecord = useMemberOperation('cancelRecord')
    const prepareRebuildTarget = useMemberOperation('prepareRebuildTarget')
    let inner = null
    let activeBridge = null
    let router = null

    function go(path) {
      if (router) router.push(path).catch(() => {})
    }

    function stateError(state) {
      if (state.status === 'error') return new Error(state.error?.message || state.error?.code || '数据同步读取失败')
      if (state.status === 'forbidden') return new Error(state.reason || '没有权限读取这条同步数据')
      if (state.status === 'empty') return new Error('没有符合条件的同步数据')
      return new Error('数据同步读取失败')
    }

    async function readValue(name, params = {}, inputs = {}) {
      const state = await member.data.read(name, params, inputs)
      if (state.status === 'ready') return state.value
      throw stateError(state)
    }

    function batchRef(primaryKey) {
      return { className: 'platform:SyncBatch', primaryKey: String(primaryKey) }
    }

    function targetRef(primaryKey) {
      return { className: 'platform:SyncTarget', primaryKey: String(primaryKey) }
    }

    function modelRef(primaryKey) {
      return { className: 'platform:SyncModel', primaryKey: String(primaryKey) }
    }

    async function applyParam(param, value) {
      if (!await param.set(value)) throw new Error('未切换同步目标，操作已取消')
      await nextTick()
      if (param.value.value?.primaryKey !== value.primaryKey || param.value.value?.className !== value.className)
        throw new Error('同步目标已变更，请重新选择')
    }

    async function waitOperation(operation, what) {
      let current = operation.state.value
      for (let attempt = 0; current.status !== 'ready' && attempt < 80; attempt += 1) {
        await new Promise(resolve => setTimeout(resolve, 50))
        current = operation.state.value
      }
      if (current.status !== 'ready') throw new Error(`${what}操作尚未就绪，请稍后重试`)
    }

    function writeResultData(result, what) {
      if (!result || result.decision !== 'confirm') throw new Error(`${what}已取消`)
      const response = result.response
      if (!response || response.kind !== 'dispatched') throw new Error(response?.message || `${what}未执行`)
      const outcome = response.outcome
      if (outcome?.kind === 'success') return outcome.data ?? {}
      throw new Error(outcome?.message || `${what}失败`)
    }

    // Route the original views' axios-shaped calls onto the member's platform reads and named operations.
    // No synchronization request leaves the browser from this component.
    const platformBridge = {
      async request({ method, url, params, body }) {
        const path = String(url || '').split('?')[0]
        if (method === 'GET' && path === '/v1/data-sync/runs') {
          try {
            const result = await readValue('syncRuns')
            // The host's compact summary deliberately returns HTTP 200 on
            // plugin outages. Never present its fallback zero as a real count.
            if (result?.unavailable || !Array.isArray(result?.items)) throw new Error('同步服务不可用')
            runsWarning.value = ''
            return result
          } catch (cause) {
            runsWarning.value = '同步记录暂时无法读取，当前数量不代表实际批次。请刷新重试。'
            throw cause
          }
        }
        if (method === 'GET' && path === '/v1/application/targets') {
          try {
            const result = await readValue('syncTargets')
            targetWarning.value = ''
            return result
          } catch (cause) {
            targetWarning.value = '目标系统读取失败，请刷新重试。'
            throw cause
          }
        }
        if (method === 'POST' && path === '/v1/application/targets/platform-auto') {
          throw new Error('平台未声明自动创建目标的操作，请使用已配置的同步目标')
        }
        if (method !== 'GET' && /^\/v1\/application\/targets(?:\/\d+)?(?:\/test)?$/.test(path)) {
          throw new Error('当前投影未开放目标配置、连接测试或删除，请联系管理员配置同步目标。')
        }
        if (method === 'GET' && /^\/v1\/ontology\/?$/.test(path)) return await readValue('syncModels')
        let match = path.match(/^\/v1\/ontology\/(\d+)\/release-candidates$/)
        if (method === 'GET' && match) {
          return await readValue('syncReleaseCandidates', {}, { syncModel: modelRef(match[1]) })
        }
        match = path.match(/^\/v1\/application\/targets\/(\d+)\/structure-preflight$/)
        if (method === 'GET' && match) {
          return await readValue('syncTargetPreflight', { refresh: params?.refresh === 1 || params?.refresh === true },
            { target: targetRef(match[1]) })
        }
        if (method === 'POST' && path === '/v1/application/onn-sync-runs/preflight') {
          return await readValue('syncPreflight', { request: body })
        }
        if (method === 'GET' && path === '/v1/application/smartqa/domain-status') return await readValue('syncSmartqaStatus')
        if (method === 'GET' && (match = path.match(/^\/v1\/application\/onn-sync-runs\/(\d+)$/))) {
          return await readValue('syncExecution', {}, { batchTarget: batchRef(match[1]) })
        }
        if (method === 'POST' && /^\/v1\/application\/onn-sync-runs$/.test(path)) {
          const targetId = Number(body?.target_id || (Array.isArray(body?.target_ids) ? body.target_ids[0] : 0) || 0)
          if (!targetId) throw new Error('同步目标缺失，无法创建同步任务')
          await applyParam(targetParam, targetRef(targetId))
          await waitOperation(createRecord, '创建同步任务')
          const result = await createRecord.run({ request: body })
          return writeResultData(result, '创建同步任务')
        }
        match = path.match(/^\/v1\/application\/targets\/(\d+)\/prepare-rebuild$/)
        if (method === 'POST' && match) {
          const releaseCandidateId = Number(params?.release_candidate_id || 0)
          if (!releaseCandidateId) throw new Error('缺少候选版本，无法准备目标重建')
          await applyParam(targetParam, targetRef(match[1]))
          await waitOperation(prepareRebuildTarget, '准备目标重建')
          const result = await prepareRebuildTarget.run({ releaseCandidateId })
          return writeResultData(result, '准备目标重建')
        }
        if (method === 'POST' && (match = path.match(/^\/v1\/application\/onn-sync-runs\/(\d+)\/cancel$/))) {
          await applyParam(batchTarget, batchRef(match[1]))
          await waitOperation(cancelRecord, '取消同步运行')
          const result = await cancelRecord.run({})
          return writeResultData(result, '取消同步运行')
        }
        match = path.match(/^\/v1\/application\/releases\/(\d+)$/)
        if (method === 'GET' && match) return await readValue('syncBatch', {}, { batchTarget: batchRef(match[1]) })
        match = path.match(/^\/v1\/application\/releases\/(\d+)\/progress$/)
        if (method === 'GET' && match) return await readValue('syncBatchProgress', {}, { batchTarget: batchRef(match[1]) })
        match = path.match(/^\/v1\/application\/releases\/(\d+)$/)
        if (method === 'DELETE' && match) {
          await applyParam(batchTarget, batchRef(match[1]))
          // The operation descriptor is re-admitted for the new target; wait until its availability read settles.
          await waitOperation(deleteRecord, '删除同步记录')
          return writeResultData(await deleteRecord.run({}), '删除同步记录')
        }
        throw new Error(`该同步操作尚未迁移到平台投影读法：${method} ${path}`)
      },
    }

    onMounted(async () => {
      try {
        activeBridge = platformBridge
        setSyncPlatformBridge(platformBridge)
        const pinia = createPinia()
        router = createRouter({
          history: createMemoryHistory(),
          routes: [
            { path: '/runs', component: SyncRunsV2 },
            { path: '/start', component: StartSyncV2 },
            { path: '/start/data', component: { render: () => h(SyncWizardV2, { mode: 'data' }) } },
            { path: '/start/semantic', component: { render: () => h(SyncWizardV2, { mode: 'semantic' }) } },
          ],
        })
        router.beforeEach(to => {
          if (to.matched.length) return true
          message.warning('该功能尚未接入同步投影，当前页面已保留。')
          return false
        })
        router.afterEach((to, _from, failure) => { if (!failure) activePath.value = to.path })
        await router.push({ path: '/runs', query: readInitialRouteQuery() })
        if (!router) return
        await router.isReady()
        if (!host.value || !router) return
        inner = createApp({
          name: 'GewuDataSyncRuntime',
          render: () => {
            const list = activePath.value === '/runs'
            const warning = list ? runsWarning.value : targetWarning.value
            return [
              warning && h(Alert, { type: 'warning', message: warning, showIcon: true }),
              !list && h(Alert, { type: 'info', message: '使用已有同步目标。当前投影未开放创建目标和连接测试。' }),
              h(RouterView),
            ]
          },
        })
        inner.use(pinia)
        inner.use(router)
        installAntdComponents(inner)
        // The platform read resolves the governance project from the reader's domain; the original store only
        // needs a positive number so its watchers load the list.
        // Keep the view's activation marker local to this nested Pinia. The
        // original setter would overwrite the host's currentProjectId storage.
        useProjectStore(pinia).$patch({ currentProjectId: 1, currentProject: { id: 1 } })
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
      clearSyncPlatformBridge(activeBridge)
      activeBridge = null
    })

    return {
      host,
      error,
      activePath,
      go,
      originalStyles: `${EMITTED_STYLES}${HOST_STYLES}@scope (.gewu-data-sync-root) { ${ResetCss}${ThemeCss.replaceAll(':root', ':scope')} }`,
    }
  },
})

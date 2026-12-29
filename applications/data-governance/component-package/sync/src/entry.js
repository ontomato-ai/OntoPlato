/* global window, URLSearchParams, setTimeout */
import { createApp, defineComponent, h, nextTick, onBeforeUnmount, onMounted, ref, shallowRef, shallowReactive, useSlots } from 'vue'
import { bindFeature, sections } from './feature-members'
export { GewuSyncApiSources, GewuSyncFlows, GewuSyncTools } from './feature-members'
import { createPinia } from 'pinia'
import { createMemoryHistory, createRouter } from 'vue-router'
import { useMember, useMemberOperation, useMemberParam } from '@ontomato/sdk/panel'
import {
  Alert, Button, Collapse, CollapsePanel, ConfigProvider, Drawer, Empty, Input, InputSearch, Modal,
  Checkbox, Form, FormItem, InputNumber, InputPassword, Radio, RadioButton, RadioGroup,
  Space, Steps, Switch, Textarea, message, CheckboxGroup, Dropdown, Menu, MenuItem, Segmented, SelectOption,
  Pagination, Popconfirm, Progress, Select, Spin, Table, TabPane, Tabs, Tag, Tooltip,
} from 'ant-design-vue'
import ResetCss from 'ant-design-vue/dist/reset.css?inline'
import ThemeCss from '@/styles/theme.css?inline'
import SyncApp from '@/App.vue'
import SyncV2Layout from '@/views/v2/SyncV2Layout.vue'
import SyncRunsV2 from '@/views/v2/SyncRunsV2.vue'
import StartSyncV2 from '@/views/v2/StartSyncV2.vue'
import SyncWizardV2 from '@/views/v2/SyncWizardV2.vue'
import { useProjectStore } from '@/stores/project'
import { clearSyncPlatformBridge, setSyncPlatformBridge } from './bridge.js'
import { publishPlatformOntologyThroughBridge } from '../../shared/platform-ontology-publish.mjs'
import { createSyncPlatformOntologyBridge } from './platform-ontology-bridge.mjs'

// Replaced at build time with every CSS asset emitted by Vite (the original
// scoped styles of the sync Vue components).
const EMITTED_STYLES = '__GEWU_SYNC_STYLES_PLACEHOLDER__'

const HOST_STYLES = `
.gewu-data-sync-root { display: flex; flex-direction: column; flex: 1 1 auto; min-width: 0; min-height: 0; height: 100%; }
.gewu-data-sync-host { container: gewu-sync / inline-size; flex: 1 1 auto; min-width: 0; min-height: 0; overflow: auto; }
.gewu-data-sync-host .sync-v2-main > .ant-alert { margin-bottom: 12px; }
.gewu-data-sync-error { margin: 16px; padding: 12px 16px; border-radius: 8px; background: #fef2f2; color: #b91c1c; font-size: 13px; }
`

// The SDK mounts inside a panel, not a separate document. Keep the source
// reset/theme order and redirect their document selectors to this root only.
const PANEL_THEME = (ResetCss + ThemeCss).replace(/:root|\b(?:html|body)\b(?=[\s,:{])/g, ':scope')

const ANTD_COMPONENTS = [
  Alert, Button, Collapse, CollapsePanel, ConfigProvider, Drawer, Empty, Input, InputSearch, Modal,
  Checkbox, Form, FormItem, InputNumber, InputPassword, Radio, RadioButton, RadioGroup,
  Space, Steps, Switch, Textarea, CheckboxGroup, Dropdown, Menu, MenuItem, Segmented, SelectOption,
  Pagination, Popconfirm, Progress, Select, Spin, Table, TabPane, Tabs, Tag, Tooltip,
]

function installAntdComponents(app) {
  // Both original upload controls only read a local file before submission.
  // No XHR transport, default upload action or access to a host session.
  app.component('AUpload', defineComponent({
    inheritAttrs: false,
    props: { beforeUpload: Function, accept: String },
    emits: ['change'],
    setup(props, { slots, emit }) {
      const input = ref()
      return () => h('span', [
        h('span', { onClick: () => input.value?.click() }, slots.default?.()),
        h('input', { type: 'file', hidden: true, ref: input, accept: props.accept,
          async onChange(event) {
            const file = event.target.files[0]
            event.target.value = ''
            if (!file) return
            await props.beforeUpload?.(file)
            emit('change', { file })
          } }),
      ])
    },
  }))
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
    const runsWarning = ref('')
    const targetWarning = ref('')
    const member = useMember()
    const slots = useSlots()
    const placement = shallowRef(null)
    // Separate the projection lifetime from the router view. Two consecutive
    // slot placements may share a host vnode; never reuse its previous owner.
    const owners = shallowReactive(new Map())
    const taskRequests = bindFeature('batches', member)
    const context = {
      applyParam, waitOperation, writeResultData, stateError, projectId: null,
      active: () => !!router,
      attach(key, view, request) {
        const current = { key, view, request }
        owners.set(key, current)
        return () => { if (owners.get(key) === current) owners.delete(key) }
      },
    }
    function section(key) {
      return defineComponent({
        setup() {
          placement.value = key
          onBeforeUnmount(() => { if (placement.value === key) placement.value = null })
          return () => owners.has(key) ? h(owners.get(key).view) : h(Spin)
        },
      })
    }
    const batchTarget = useMemberParam('batchTarget')
    const targetParam = useMemberParam('target')
    const deleteRecord = useMemberOperation('deleteRecord')
    const createRecord = useMemberOperation('createRecord')
    const cancelRecord = useMemberOperation('cancelRecord')
    const prepareRebuildTarget = useMemberOperation('prepareRebuildTarget')
    let inner = null
    let activeBridge = null
    let router = null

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
      if (result?.decision === 'cancel') throw Object.assign(new Error(`${what}已取消`), { code: 'USER_CANCELLED', outcomeKind: 'cancelled' })
      if (!result || result.decision !== 'confirm') throw Object.assign(new Error(`${what}未收到回执`), { outcomeKind: 'unknown' })
      const response = result.response
      if (!response || response.kind !== 'dispatched') throw new Error(response?.message || `${what}未执行`)
      const outcome = response.outcome
      if (outcome?.kind === 'success') return outcome.data ?? {}
      const failure = new Error(outcome?.message || `${what}失败`)
      failure.code = outcome?.code || response?.code || ''
      failure.outcomeKind = outcome?.kind || response?.kind || ''
      failure.outcome = outcome || null
      throw failure
    }


    // Route the original views' axios-shaped calls onto the member's platform reads and named operations.
    // No synchronization request leaves the browser from this component.
    const platformBridge = {
      async request({ method, url, params, body, isCurrent }) {
        const path = String(url || '').split('?')[0]
        if (!router) throw Error('数据同步面板已关闭')
        if (placement.value && !/^\/v1\/(application\/targets$|ontology\/)/.test(path)) {
          const page = owners.get(placement.value)
          if (!page || page.key !== placement.value) throw Error('模块已切换，请重新操作')
          return page.request({ method, url, params, body }, { ...context, active: () => !!router && owners.get(placement.value) === page })
        }
        if (method === 'GET' && path === '/v1/data-sync/runs') {
          try {
            const result = await readValue('syncRuns')
            // The host's compact summary deliberately returns HTTP 200 on
            // plugin outages. Never present its fallback zero as a real count.
            if (result?.unavailable || !Array.isArray(result?.items)) throw new Error('同步服务不可用')
            runsWarning.value = ''
            if (router?.currentRoute.value.path !== '/runs') return result
            const { active_count, failed_count, execution_active_count, execution_failed_count } = result
            try {
              const taskCounts = await readValue('taskCounts', { request: {
                active_count, failed_count, execution_active_count, execution_failed_count,
              } })
              return { ...result, taskCounts }
            } catch {
              runsWarning.value = '同步任务状态汇总暂不可用，请核对指标权限。下方仍显示实际任务记录。'
              return { ...result, taskCounts: null }
            }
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
        if (method === 'GET' && path === '/v1/ontology/publish-platform') {
          const ontologyId = Number(params?.ontology_id || params?.ontologyId || 0)
          if (!Number.isSafeInteger(ontologyId) || ontologyId <= 0) {
            throw Object.assign(new Error('请先明确选择要核对的本体；未写入任何内容'), { code: 'PLATFORM_ONTOLOGY_SELECTION_REQUIRED' })
          }
          const ontologyBridge = createSyncPlatformOntologyBridge(member, writeResultData)
          return await ontologyBridge.previewPlatformOntologyPublish(ontologyId)
        }
        if (method === 'POST' && path === '/v1/ontology/publish-platform') {
          const ontologyId = Number(body?.ontology_id || 0)
          if (!Number.isSafeInteger(ontologyId) || ontologyId <= 0) {
            throw Object.assign(new Error('请先明确选择要发布的本体；未写入任何内容'), { code: 'PLATFORM_ONTOLOGY_SELECTION_REQUIRED' })
          }
          const project = Number(params?.project_id || body?.project_id || context.projectId || 0)
          const stillCurrent = () => !!router && Number(context.projectId) === project &&
            (typeof isCurrent !== 'function' || isCurrent() === true)
          const ontologyBridge = createSyncPlatformOntologyBridge(member, writeResultData)
          const action = body?.action === undefined ? 'start' : body.action
          const planId = body?.plan_id ?? body?.planId
          if (!['start', 'resume', 'stop'].includes(action)) {
            throw Object.assign(new Error('分步发布动作无法识别；未写入任何内容'), { code: 'PLATFORM_ONTOLOGY_PUBLISH_INVALID_PREVIEW' })
          }
          return await publishPlatformOntologyThroughBridge(ontologyBridge, {
            ontologyId, projectId: project, action, ...(planId ? { planId: String(planId) } : {}), isCurrent: stillCurrent,
          })
        }
        if (method === 'POST' && path === '/v1/analytics-semantics/publish-native') {
          // Targetless platform operations cannot use useMemberOperation: that
          // API only admits single-object member writes. Call the panel instance
          // with an explicit null target, as an OperationButton targetless action does.
          const operationId = member.instance.operationIdOf(member.key, 'publishNativeSemantics')
          const result = await member.instance.writeOperation(operationId, {
            call: { target: null, input: { project_id: Number(body?.project_id || 0) } },
          })
          return writeResultData(result, '发布问数语义')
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
        return taskRequests({ method, url, params, body }, context)
      },
    }

    onMounted(async () => {
      try {
        const scope = await readValue('syncContext')
        if (!host.value) return
        context.projectId = scope.projectId
        if (!Number.isSafeInteger(context.projectId) || context.projectId <= 0) throw Error('请先关联数据治理项目')
        setSyncPlatformBridge(platformBridge)
        activeBridge = platformBridge
        const pinia = createPinia()
        const page = (view, props) => ({
          render() {
            const list = view === SyncRunsV2
            const warning = list ? runsWarning.value : targetWarning.value
            return [
              warning && h(Alert, { type: 'warning', message: warning, showIcon: true }),
              h(view, props),
            ]
          },
        })
        router = createRouter({
          history: createMemoryHistory(),
          routes: [{
            path: '/',
            component: SyncV2Layout,
            children: [
              ...Object.entries(sections).filter(([key]) => slots[key]).map(([key, path]) => ({ path, component: section(key) })),
              { path: 'runs', component: page(SyncRunsV2) },
              { path: 'start', component: page(StartSyncV2) },
              { path: 'start/data', component: page(SyncWizardV2, { mode: 'data' }) },
              { path: 'start/semantic', component: page(SyncWizardV2, { mode: 'semantic' }) },
            ],
          }],
        })
        router.beforeEach(to => {
          if (to.matched.length) return true
          message.warning('该功能尚未接入同步投影，当前页面已保留。')
          return false
        })
        const query = readInitialRouteQuery()
        await router.push({ path: query.batch_id || query.run ? '/runs' : '/start', query })
        if (!router) return
        await router.isReady()
        if (!host.value || !router) return
        inner = createApp(SyncApp)
        inner.use(pinia)
        inner.use(router)
        installAntdComponents(inner)
        // Only the server resolves the reader's domain project; never mutate host storage.
        useProjectStore(pinia).$patch({ currentProjectId: context.projectId, currentProject: { id: context.projectId } })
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
      context,
      error,
      originalStyles: `@scope (.gewu-data-sync-root) { ${PANEL_THEME} }${EMITTED_STYLES}${HOST_STYLES}`,
    }
  },
})

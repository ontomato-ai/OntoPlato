import { defineComponent, h, onBeforeUnmount, onMounted } from 'vue'
import { useMember, useMemberOperation, useMemberParam } from '@ontomato/sdk/panel'
import { syncFeatures, syncActions, syncReads } from '../../../../../packages/contracts/src/sync-features'
import ApiSources from '@/views/v2/ApiSourcesV2.vue'
import Flows from '@/views/v2/FlowsV2.vue'
import Tools from '@/views/v2/DataToolsV2.vue'

// The original views run in the shell's router and Pinia. The member which
// owns the active route binds its own reads/operations inside the panel scope.
export const sections = { api: '/api-sources', flows: '/flows', tools: '/tools' }
const pages = { api: ApiSources, flows: Flows, tools: Tools }
const tasks = new Set(['apiDispatches', 'flowOverview', 'deleteDispatch', 'dispatchPolicy', 'initializeDispatch', 'deleteFlowRun'])
const routes = [...syncReads, ...syncActions].map(spec => {
  const path = '/v1' + spec.path.replace(':project', '(?<project>[1-9]\\d*)').replace(':id', '(?<id>[A-Za-z0-9_-]+)')
  return { ...spec, pattern: new RegExp('^' + path + '$') }
})

export function bindFeature(feature, member) {
  const permitted = routes.filter(spec => spec.feature === feature || (feature === 'batches' &&
    (spec.feature === 'targets' || tasks.has(spec.name))))
  const effects = new Map()
  const targets = new Map()
  for (const spec of permitted.filter(s => s.label)) {
    effects.set(spec.name, useMemberOperation(spec.name))
    if (!targets.has(spec.feature)) targets.set(spec.feature, useMemberParam(syncFeatures[spec.feature].input))
  }
  let writing = false
  return async function invoke({ method, url, body, params }, ctx) {
    const path = url.split('?')[0]
    const spec = permitted.find(route => route.method === method && route.pattern.test(path))
    if (!spec) throw Error('当前投影不支持此操作，请核对同步入口。')
    const { id, project } = spec.pattern.exec(path).groups || {}
    if (project && project !== String(ctx.projectId)) throw Error('项目已切换，请重新打开数据同步。')
    const request = {}
    if (id) request.id = id
    if (spec.query) request.query = Object.fromEntries(spec.query
      .filter(name => params?.[name] != null).map(name => [name, params[name]]))
    if (body != null) {
      const { project_id, projectId, ...payload } = body
      request.body = payload
    }
    if (!spec.label) {
      const result = await member.data.read(spec.name, { request }, {})
      if (result.status !== 'ready') throw ctx.stateError(result)
      return result.value
    }
    if (writing) throw Error('请先完成上一次确认')
    const operation = effects.get(spec.name)
    const param = targets.get(spec.feature)
    const primaryKey = spec.feature === 'targets' ? request.query?.candidate_key : id || String(ctx.projectId)
    if (!primaryKey) throw Error('请先选择平台目标')
    const ref = { className: syncFeatures[spec.feature].type, primaryKey }
    writing = true
    try {
      await ctx.applyParam(param, ref)
      await ctx.waitOperation(operation, spec.label)
      if (param.value.value?.primaryKey !== ref.primaryKey || !ctx.active()) throw Error('操作对象已变化，请重新选择')
      const result = await operation.run({ request })
      // Closing a confirmation is neither a failure nor permission to proceed to the wizard.
      if ((spec.name === 'certifyBinding' || spec.feature === 'targets') && result?.decision === 'cancel') return { cancelled: true }
      return ctx.writeResultData(result, spec.label)
    } finally { writing = false }
  }
}

function pageMember(key) {
  return defineComponent({
    name: syncFeatures[key].component,
    inheritAttrs: false,
    props: { context: Object },
    setup(props) {
      const request = bindFeature(key, useMember())
      let release
      onMounted(() => { release = props.context?.attach(key, pages[key], request) })
      onBeforeUnmount(() => release?.())
      return () => props.context ? null : h('span', { role: 'status' }, '请从格物数据同步面板打开。')
    },
  })
}
export const GewuSyncApiSources = pageMember('api')
export const GewuSyncFlows = pageMember('flows')
export const GewuSyncTools = pageMember('tools')

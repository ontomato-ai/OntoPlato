import { mountPanel, usePanelContext } from '@ontomato/sdk/panel'
import { inject, provide } from 'vue'

await mountPanel({
  setup() {
    const ctx = usePanelContext()
    const host = inject('gewu.entry.v1', null)
    if (!host) throw new Error('格物内置服务未装配')
    const inst = ctx.instance
    inst.state.setState({ adapterTarget: { className: 'platform:DataAdapterConfig', primaryKey: 'domain' } })
    const op = name => inst.operationIdOf('modeling', name)
    provide('gewu.modeling.ops.v1', Object.freeze({
      ...host,
      refresh: () => ctx.refreshObjects(),
      testSource: (draft, sourceId) => inst.readOperation(op('testSource'), { input: { draft, parameters: { sourceId } } }),
      saveSource: values => inst.writeOperation(op('saveSource'), { call: {
        target: { kind: 'object', objectType: 'platform:DataAdapterConfig', primaryKey: 'domain' }, input: { values },
      } }),
      run(name, call) {
        const path = inst.memberPathOf('modeling')
        return inst.writeOperation(op(name), { call }, path.length > 1 || path[0]?.selection ? { memberPath: path } : undefined)
      },
      upload(key, file) {
        if (!key || !file?.size || file.size > 52428800) throw new Error('附件或会话无效')
        return inst.uploadFile(op('stageFile'), file, { input: '/file', target: {
          kind: 'object', objectType: 'platform:AgentSession', primaryKey: key,
        } })
      },
    }))
    return {}
  },
})

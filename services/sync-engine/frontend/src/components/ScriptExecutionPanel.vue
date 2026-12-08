<template>
  <a-button v-if="state.plugin_enabled || state.assets.length || state.tasks.length" size="small" @click="show">{{ state.plugin_enabled ? '脚本与执行器' : '脚本执行历史' }}</a-button>
  <a-modal v-model:open="open" title="DAG 脚本执行插件" :width="980" :footer="null" :body-style="{ maxHeight: '75vh', overflowY: 'auto' }" @cancel="stopPolling">
    <a-alert v-if="error" type="error" :message="error" show-icon />
    <a-alert v-if="state.lineage?.impact?.requires_review" type="warning" message="血缘发生变化，旧脚本需要适配并发布新版本，已开始的运行保持原快照。" show-icon />
    <a-space class="execution-toolbar" wrap>
      <a-tag :color="state.plugin_enabled ? 'green' : 'default'">{{ state.plugin_enabled ? '插件已启用' : '插件未启用' }}</a-tag>
      <a-button @click="refresh">刷新状态</a-button>
      <span>内置数据、ontomap、术语、知识同步可独立运行。</span>
    </a-space>
    <a-alert v-if="!state.workers.length" type="warning" message="当前没有脚本执行器在线。安装插件还需由部署人员将共享执行器切换为 scripts 镜像并启用 dag 进程；仅开关插件不会安装 Java/Node。内置同步仍可运行。" show-icon />
    <div v-for="worker in state.workers" :key="worker.worker_id" class="execution-worker">
      {{ worker.worker_id }}
      <a-tag v-for="(capability, language) in worker.capabilities" :key="language" :color="capability.available ? 'green' : 'default'">{{ language }}：{{ capability.available ? '可用' : '未安装' }}</a-tag>
    </div>
    <a-divider>数据库使用模板</a-divider>
    <a-space wrap>
      <a-select v-model:value="templateTarget" :options="targetOptions" style="width: 180px" />
      <a-select v-model:value="language" :options="languages" style="width: 150px" />
      <a-button @click="downloadTemplate">下载连接与 CRUD 模板</a-button>
    </a-space>
    <template v-if="state.plugin_enabled">
      <a-divider>发布脚本版本</a-divider>
      <a-textarea v-model:value="requirements" :rows="2" placeholder="描述转换要求，AI 根据当前血缘和所选插件模板生成草稿，检查后再发布。" />
      <a-button class="execution-submit" :loading="busy" @click="generateDraft">AI 生成脚本草稿</a-button>
      <a-alert v-if="draftWarning" type="warning" :message="draftWarning" show-icon />
      <a-space class="execution-toolbar" wrap>
        <a-input v-model:value="scriptName" placeholder="脚本名称" style="width: 200px" />
        <a-input v-model:value="targetIds" placeholder="目标连接 ID，逗号分隔；可留空" style="width: 280px" />
        <a-input v-model:value="sourceRefs" placeholder="来源 scan_id，逗号分隔；只读" style="width: 280px" />
        <a-input-number v-model:value="timeout" :min="1" :max="7200" addon-after="秒" />
      </a-space>
      <a-textarea v-model:value="source" :rows="9" placeholder="粘贴所选语言脚本。Java 入口为 Main；版本发布后不可修改，变更需发布新版本。" />
      <a-collapse><a-collapse-panel key="contracts" header="输入输出与运行契约（可选）">
        <a-input v-model:value="lineageRefs" placeholder="依赖引用，逗号分隔，例如 mapping:规则ID、class:对象名；留空保守检查全部血缘" />
        <a-textarea v-model:value="inputSchema" :rows="3" placeholder="输入 JSON Schema，例如 {}" />
        <a-textarea v-model:value="outputSchema" :rows="3" placeholder="输出 JSON Schema；向 DATAGOV_RESULT_PATH 写 JSON 传给下游" />
        <a-space><a-input-number v-model:value="memoryMb" :min="64" placeholder="虚拟内存 MB" /><a-input-number v-model:value="cpuSeconds" :min="1" placeholder="CPU 秒数" /></a-space>
      </a-collapse-panel></a-collapse>
      <a-button class="execution-submit" type="primary" :loading="busy" @click="publishScript">验证并发布新版本</a-button>
      <a-divider>创建 DAG</a-divider>
      <a-space class="execution-toolbar"><a-input v-model:value="dagName" placeholder="流程名称" /><a-button @click="addScriptNodes">填入已发布脚本节点</a-button></a-space>
      <a-textarea v-model:value="dagJson" :rows="6" placeholder='节点 JSON 数组，例如 [{"id":"step1","script_id":"已发布脚本ID","depends_on":[]}]' />
      <a-button class="execution-submit" :loading="busy" @click="publishDag">发布流程版本</a-button>
    </template>
    <a-divider>脚本与流程版本</a-divider>
    <a-space class="execution-toolbar"><a-select v-model:value="compareBefore" :options="versionOptions" placeholder="旧版本" style="width: 220px" /><a-select v-model:value="compareAfter" :options="versionOptions" placeholder="新版本" style="width: 220px" /><a-button @click="compareVersions">查看差异</a-button></a-space>
    <a-table :data-source="state.assets" :columns="assetColumns" row-key="id" size="small" table-layout="fixed" :pagination="assetPagination" @change="changeAssetPage" :scroll="{ x: 850 }">
      <template #bodyCell="{ column, record }">
        <template v-if="column.key === 'actions' && record.kind === 'dag' && record.status === 'ready' && state.plugin_enabled">
          <a-space><a-button size="small" @click="runDag(record.id, true)">校验连接</a-button><a-button size="small" @click="runDag(record.id, false)">执行</a-button></a-space>
        </template>
      </template>
    </a-table>
    <a-divider>最近执行记录</a-divider>
    <a-table :data-source="state.tasks" :columns="taskColumns" row-key="id" size="small" table-layout="fixed" :pagination="taskPagination" @change="changeTaskPage" :scroll="{ x: 850 }">
      <template #bodyCell="{ column, record }">
        <template v-if="column.key === 'actions'">
          <a-space><a-button size="small" @click="showDetail(record.id)">过程与日志</a-button><a-button v-if="['queued', 'running'].includes(record.status)" size="small" @click="cancelRun(record.id)">取消</a-button><a-button v-if="record.kind === 'dag' && ['failed','cancelled','interrupted'].includes(record.status) && state.plugin_enabled" size="small" @click="retryRun(record.id)">恢复未完成节点</a-button></a-space>
        </template>
      </template>
    </a-table>
  </a-modal>
  <a-modal v-model:open="detailOpen" title="执行过程与日志" :width="800" :footer="null">
    <a-space v-if="detail?.node_ids?.length"><span>节点完整日志</span><a-select style="width: 200px" :options="detail.node_ids.map(id => ({ value: id, label: id }))" @change="showNodeLog" /></a-space>
    <pre class="execution-log">{{ JSON.stringify(detail, null, 2) }}</pre>
  </a-modal>
</template>

<script setup>
import { computed, onBeforeUnmount, onMounted, onActivated, watch, ref } from 'vue'
import { message, Modal } from 'ant-design-vue'
import { scriptExecution } from '@/api'

const props = defineProps({ projectId: { type: [String, Number], required: true } })
const open = ref(false), busy = ref(false), error = ref(''), detailOpen = ref(false), detail = ref(null)
const state = ref({ plugin_enabled: false, workers: [], assets: [], tasks: [] })
const language = ref('python'), templateTarget = ref('postgresql'), scriptName = ref(''), targetIds = ref(''), timeout = ref(300)
const sourceRefs = ref('')
const lineageRefs = ref(''),inputSchema=ref('{}'),outputSchema=ref('{}'),memoryMb=ref(null),cpuSeconds=ref(null)
const compareBefore=ref(),compareAfter=ref()
const versionOptions=computed(()=>state.value.assets.map(a=>({value:a.id,label:`${a.name} · ${a.id.slice(0,8)}`})))
const source = ref(''), requirements = ref(''), dagName = ref(''), dagJson = ref('[]')
const draftWarning = ref('')
const loaded = ref(false)
const detailRunId = ref('')
const detailNodeId=ref('')
const languages = [{ value: 'python', label: 'Python' }, { value: 'java', label: 'Java' }, { value: 'javascript', label: 'JavaScript' }]
const targetOptions = ref([{ value: 'postgresql', label: 'PostgreSQL' }, { value: 'mysql', label: 'MySQL' }])
const pagination = { defaultPageSize: 10, size: 'small', showSizeChanger: true, pageSizeOptions: ['10', '20', '50', '100'], showTotal: total => `共 ${total} 项` }
const assetPagination=ref({...pagination,current:1,pageSize:10,total:0}),taskPagination=ref({...pagination,current:1,pageSize:10,total:0})
function changeAssetPage(value){assetPagination.value={...assetPagination.value,...value};void refresh()}
function changeTaskPage(value){taskPagination.value={...taskPagination.value,...value};void refresh()}
async function compareVersions(){
  try { detailRunId.value='';detailNodeId.value='';detail.value=await scriptExecution.compare(props.projectId,compareBefore.value,compareAfter.value);detailOpen.value=true }
  catch(e){error.value=e.message}
}
const assetColumns = [{ title: '名称', dataIndex: 'name', width: 160, ellipsis: true }, { title: '版本 ID', dataIndex: 'id', width: 170, ellipsis: true }, { title: '类型', dataIndex: 'kind', width: 80 }, { title: '状态', dataIndex: 'status', width: 95 }, { title: '说明', dataIndex: 'error_message', ellipsis: true }, { title: '操作', key: 'actions', width: 190 }]
const taskColumns = [{ title: '任务 ID', dataIndex: 'id', width: 220, ellipsis: true }, { title: '类型', dataIndex: 'kind', width: 80 }, { title: '状态', dataIndex: 'status', width: 100 }, { title: '错误', dataIndex: 'error_message', ellipsis: true }, { title: '操作', key: 'actions', width: 190 }]
let pollTimer
function stopPolling() { clearTimeout(pollTimer) }
async function refresh() {
  stopPolling()
  try {
    state.value = await scriptExecution.overview(props.projectId)
    if(open.value){
      const [assets,tasks]=await Promise.all([scriptExecution.history(props.projectId,{kind:'assets',page:assetPagination.value.current,page_size:assetPagination.value.pageSize}),
        scriptExecution.history(props.projectId,{kind:'tasks',page:taskPagination.value.current,page_size:taskPagination.value.pageSize})])
      state.value.assets=assets.items;state.value.tasks=tasks.items
      assetPagination.value.total=assets.total;taskPagination.value.total=tasks.total
    }
    if(detailOpen.value && detailRunId.value){
      const value=await scriptExecution.detail(props.projectId,detailRunId.value,detailNodeId.value||undefined)
      detail.value=detailNodeId.value?{...value,node_ids:detail.value.node_ids}:value
    }
    loaded.value = true
    if (state.value.template_catalog?.length) targetOptions.value = state.value.template_catalog.map(p => ({ value: p.target_type, label: p.name }))
    error.value = ''
  }
  catch (e) { error.value = e.message }
  if (open.value) pollTimer = setTimeout(refresh, 5000)
}
async function show() { open.value = true; await refresh() }
async function act(action) {
  busy.value = true
  try { await action(); await refresh() } catch (e) { error.value = e.message } finally { busy.value = false }
}
function publishScript() {
  return act(() => scriptExecution.publishScript(props.projectId, { name: scriptName.value, language: language.value, source: source.value,
    input_schema:JSON.parse(inputSchema.value),output_schema:JSON.parse(outputSchema.value),
    lineage_refs:lineageRefs.value.split(',').map(v=>v.trim()).filter(Boolean),
    resource_budget:{...(memoryMb.value?{memory_mb:memoryMb.value}:{}),...(cpuSeconds.value?{cpu_seconds:cpuSeconds.value}:{})},
    timeout_seconds: timeout.value, target_ids: targetIds.value.split(',').map(v => v.trim()).filter(Boolean).map(Number),
    source_refs: sourceRefs.value.split(',').map(v => v.trim()).filter(Boolean) }))
}
function generateDraft() {
  return act(async () => {
    const draft = await scriptExecution.generateScript(props.projectId, { language: language.value, target_type: templateTarget.value, requirements: requirements.value })
    source.value = draft.source_code
    draftWarning.value = draft.unresolved_items?.length ? `待确认：${draft.unresolved_items.join('；')}` : ''
    message.success('草稿已填入，请检查后发布')
  })
}
function addScriptNodes() {
  const scripts = state.value.assets.filter(a => a.kind === 'script' && a.status === 'ready')
  dagJson.value = JSON.stringify(scripts.map((s, i) => ({ id: `step${i + 1}`, script_id: s.id, depends_on: i ? [`step${i}`] : [] })), null, 2)
}
const publishDag = () => act(() => scriptExecution.publishDag(props.projectId, { name: dagName.value, nodes: JSON.parse(dagJson.value) }))
const runDag = (id, dryRun) => act(() => scriptExecution.run(props.projectId, id, dryRun))
const cancelRun = id => act(() => scriptExecution.cancel(props.projectId, id))
const retryRun = id => Modal.confirm({ title: '恢复未完成节点？', content: '已完成节点复用原结果。请先核对中断节点在目标端已提交的数据，确认重新执行剩余节点的副作用；不会回滚或改写历史记录。',
  onOk: () => act(() => scriptExecution.retry(props.projectId,id,true)) })
async function showDetail(id) {
  try { detailNodeId.value='';detailRunId.value = id; detail.value = await scriptExecution.detail(props.projectId, id); detailOpen.value = true }
  catch (e) { error.value = e.message }
}
async function showNodeLog(id) {
  try { detailNodeId.value=id;const node = await scriptExecution.detail(props.projectId, detailRunId.value, id); detail.value = { ...node, node_ids: detail.value.node_ids } }
  catch (e) { error.value = e.message }
}
async function downloadTemplate() {
  try {
    const blob = await scriptExecution.template(props.projectId, templateTarget.value, language.value)
    const url = URL.createObjectURL(blob), link = document.createElement('a')
    link.href = url; link.download = `${templateTarget.value}-${language.value}-template.zip`; link.click()
    setTimeout(() => URL.revokeObjectURL(url), 1000)
    message.success('模板已下载')
  } catch (e) { error.value = e.message }
}
onMounted(refresh)
onActivated(refresh)
watch(() => props.projectId, refresh)
onBeforeUnmount(stopPolling)
</script>

<style scoped>
.execution-toolbar { margin: 12px 0; }
.execution-submit { margin-top: 10px; }
.execution-worker { margin-top: 10px; }
.execution-log { white-space: pre-wrap; overflow-wrap: anywhere; max-height: 60vh; overflow: auto; }
</style>

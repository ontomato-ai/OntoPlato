<script setup>
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import { message } from 'ant-design-vue'
import api from '@/api'
import { t } from '@/i18n'
import { useAuthzStore } from '@/stores/authz'
import { publishedOntologyVersions } from '@/modules/ontology-manager/api/ontologyManagerApi'

const props = defineProps({ projectId: { type: Number, required: true }, ontologyId: { type: Number, required: true }, entityKey: { type: String, required: true } })
const authz = useAuthzStore()
const canEdit = computed(() => authz.hasProjectPermission(props.projectId, 'ontology.edit'))
const canPublish = computed(() => authz.hasProjectPermission(props.projectId, 'ontology.publish'))
const open = ref(false), versions = ref([]), release = ref(), compare = ref(), actions = ref([]), paths = ref([])
const title = ref(''), slug = ref(''), selected = ref(), page = ref(null), inputs = ref('{}'), result = ref(null)
const busy = ref(false), loading = ref(false), error = ref('')
let sequence = 0, alive = true, invocationKey = ''
onBeforeUnmount(() => { alive = false; sequence++ })
const versionOptions = computed(() => versions.value.map(v => ({ value: v.id, label: `${v.version} (#${v.id})` })))
const unwrap = r => r?.data?.data ?? r?.data ?? r
const errText = e => e?.response?.data?.message || e?.message || t('请求失败')
const comparisonLabel = c => ({ changed: t('执行契约已变化'), unavailable: t('能力不可用'), unchanged: t('执行契约未变化') })[c]
async function show() {
  open.value = true; release.value = compare.value = undefined; versions.value = []; paths.value = []; actions.value = []
  title.value = slug.value = ''; page.value = null; selected.value = undefined; error.value = ''; loading.value = true
  const seq = ++sequence
  try { const r = await api.ontology.getVersions(props.projectId, props.ontologyId); if (seq === sequence) versions.value = publishedOntologyVersions(r) }
  catch (e) { if (seq === sequence) error.value = errText(e) }
  finally { if (seq === sequence) loading.value = false }
}
async function loadPaths() {
  const seq = ++sequence
  paths.value = []; actions.value = []; selected.value = undefined; page.value = null; error.value = ''
  if (!release.value || !open.value) return
  loading.value = true
  try {
    const data = unwrap(await api.ontology.getActionViews(props.projectId, props.ontologyId, {
      ontology_version_id: release.value, entity_key: props.entityKey, compare_version_id: compare.value || undefined,
    }))
    if (seq === sequence) { actions.value = data.actions; paths.value = data.paths }
  } catch (e) { if (seq === sequence) error.value = errText(e) }
  finally { if (seq === sequence) loading.value = false }
}
watch([release, compare], () => { if (release.value && open.value) loadPaths() })
async function change(operation) {
  if (busy.value) return
  busy.value = true; error.value = ''
  try { await operation(); if (alive) await loadPaths() }
  catch (e) { if (alive) error.value = errText(e) }
  finally { busy.value = false }
}
function draft() {
  return change(() => api.ontology.createManagerBlueprint(props.projectId, props.ontologyId, {
    blueprint_key: slug.value.trim(), display_name: title.value.trim(), ontology_version_id: release.value,
    definition: { schema_version: 'action-view/v1', pages: [{ key: 'operation', title: title.value.trim(), capabilities: [{ kind: 'action', key: selected.value }] }] },
  }))
}
function openPage(row) { page.value = row; inputs.value = '{}'; result.value = null; invocationKey = ''; error.value = '' }
watch(inputs, () => { invocationKey = ''; result.value = null })
async function invoke() {
  if (busy.value || !page.value) return
  let parsed
  try { parsed = JSON.parse(inputs.value); if (!parsed || Array.isArray(parsed) || typeof parsed !== 'object') throw Error() }
  catch { message.error(t('输入必须是 JSON 对象')); return }
  busy.value = true; result.value = null; error.value = ''
  try {
    invocationKey ||= Array.from(crypto.getRandomValues(new Uint32Array(4)), x => x.toString(16).padStart(8,'0')).join('')
    result.value = unwrap(await api.ontology.invokeActionView(props.projectId, props.ontologyId, page.value.version_id, { inputs: parsed, confirmed: true, idempotency_key: invocationKey }))
    if (result.value?.success) invocationKey = ''
  } catch (e) { error.value = errText(e) }
  finally { busy.value = false }
}
function close() { if (!busy.value) { open.value = false; sequence++ } }
</script>
<template>
  <a-button size="small" @click="show">{{ $t('产品引用') }}</a-button>
  <a-drawer :open="open" :title="$t('产品引用')" width="min(560px, 100vw)" :closable="!busy" :mask-closable="!busy" @close="close">
    <div class="action-pages">
      <a-alert v-if="error" type="error" show-icon :message="error" />
      <template v-if="page">
        <a-button :disabled="busy" @click="page = null">{{ $t('返回') }}</a-button>
        <h3>{{ page.title }}</h3><p>{{ entityKey }} → {{ page.action_key }} → {{ page.title }} · #{{ release }}</p>
        <label>{{ $t('调用参数（JSON 对象）') }}<a-textarea v-model:value="inputs" :disabled="busy" :rows="4" /></label>
        <a-popconfirm :title="$t('确认执行此业务动作？')" @confirm="invoke"><a-button danger :loading="busy">{{ $t('执行动作') }}</a-button></a-popconfirm>
        <a-alert v-if="result" :type="result.success ? 'success' : 'warning'" :message="result.summary || result.status" show-icon />
      </template>
      <template v-else>
        <p>{{ entityKey }} · {{ $t('操作页只引用选定发布版本中的 Action，不复制业务逻辑或权限。') }}</p>
        <label>{{ $t('绑定发布版本') }}<a-select v-model:value="release" :options="versionOptions" :disabled="busy" /></label>
        <a-empty v-if="!loading && !versions.length && !error" :description="$t('暂无已发布版本')" />
        <template v-if="release">
          <label>{{ $t('对比发布版本（可选）') }}<a-select v-model:value="compare" :options="versionOptions.filter(v => v.value !== release)" :disabled="busy" allow-clear /></label>
          <a-spin :spinning="loading">
            <a-empty v-if="!paths.length" :description="$t('此对象在选定版本没有产品引用')" />
            <section v-for="row in paths" :key="row.version_id">
              <strong>{{ row.title }} · v{{ row.version_no }}</strong>
              <div>{{ entityKey }} → {{ row.action_key }} → {{ row.page_key }}</div>
              <a-tag>{{ row.status === 'published' ? $t('已发布') : $t('草稿') }}</a-tag><a-tag v-if="row.comparison">{{ comparisonLabel(row.comparison) }}</a-tag>
              <a-button v-if="row.status === 'published'" size="small" :disabled="busy" @click="openPage(row)">{{ $t('打开操作页') }}</a-button>
              <a-button v-else-if="canPublish && row.status === 'draft'" size="small" :disabled="busy" @click="change(() => api.ontology.publishManagerBlueprintVersion(projectId, ontologyId, row.blueprint_id, row.version_id))">{{ $t('发布') }}</a-button>
            </section>
          </a-spin>
          <template v-if="canEdit && !loading">
            <a-divider>{{ $t('新建操作页草稿') }}</a-divider>
            <a-alert v-if="!actions.length" type="info" :message="$t('此对象没有可引用的已发布 Action')" />
            <template v-else>
              <a-select v-model:value="selected" :disabled="busy" :placeholder="$t('选择 Action')" :options="actions.map(a => ({ value: a.key, label: `${a.label} (${a.key})` }))" />
              <a-input v-model:value="slug" :disabled="busy" :maxlength="120" :placeholder="$t('稳定标识')" />
              <a-input v-model:value="title" :disabled="busy" :maxlength="200" :placeholder="$t('页面标题')" />
              <a-button :disabled="!selected || !slug.trim() || !title.trim() || busy" @click="draft">{{ $t('保存草稿') }}</a-button>
            </template>
          </template>
        </template>
      </template>
    </div>
  </a-drawer>
</template>
<style scoped>
.action-pages { display: grid; gap: 12px; }
.action-pages label { display: grid; gap: 4px; }
.action-pages section { padding-block: 10px; border-bottom: 1px solid var(--border-color, #ddd); }
</style>

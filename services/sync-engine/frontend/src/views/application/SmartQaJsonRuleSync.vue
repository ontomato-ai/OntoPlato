<template>
  <section class="smartqa-jsonrule-page">
    <header class="smartqa-jsonrule-header">
      <div>
        <span>问数系统</span>
        <h2>ontomap 同步</h2>
      </div>
      <div class="smartqa-jsonrule-actions">
        <a-button
          v-if="selectedJsonRuleFormat === 'standard'"
          :loading="externalLoading"
          @click="inspectExternalUpdates"
        >
          检查问数更新
        </a-button>
        <a-button
          :loading="previewLoading"
          @click="loadPreview"
        >
          生成预览
        </a-button>
        <a-button
          :disabled="!jsonruleContent"
          @click="downloadJsonRule"
        >
          <template #icon><DownloadOutlined /></template>
          下载 ontomap
        </a-button>
        <a-button
          type="primary"
          :loading="syncLoading"
          :disabled="!preview || previewLoading"
          @click="runSync"
        >
          推送 ontomap
        </a-button>
      </div>
    </header>

    <a-alert
      v-if="externalSync"
      class="smartqa-jsonrule-alert"
      :type="externalConflictCount ? 'warning' : externalChangeCount ? 'info' : 'success'"
      show-icon
      :message="externalSyncMessage"
    >
      <template #description>
        <div class="external-sync-description">
          <span>{{ externalSyncDescription }}</span>
          <a-button
            v-if="externalChangeCount && !externalConflictCount"
            type="primary"
            size="small"
            :loading="externalApplyLoading"
            @click="applyExternalUpdates"
          >
            应用更新并刷新本体
          </a-button>
        </div>
      </template>
    </a-alert>

    <a-collapse
      v-if="externalChangeItems.length"
      class="external-sync-changes"
      ghost
    >
      <a-collapse-panel key="changes" header="查看问数更新明细">
        <div class="external-sync-change-list">
          <div v-for="item in externalChangeItems" :key="item.key" class="external-sync-change-item">
            <span :class="`change-type change-type--${item.changeType}`">{{ item.changeLabel }}</span>
            <span class="change-kind">{{ item.kindLabel }}</span>
            <div class="change-main">
              <strong>{{ item.target }}</strong>
              <small>{{ item.technicalKey }}</small>
            </div>
            <div v-if="item.changes.length" class="change-fields">
              <span v-for="(change, changeIndex) in item.changes" :key="changeIndex" class="change-field">
                <em>{{ change.label }}</em>
                <del>{{ change.oldText }}</del>
                <b>→</b>
                <ins>{{ change.newText }}</ins>
              </span>
            </div>
          </div>
        </div>
      </a-collapse-panel>
    </a-collapse>

    <a-alert
      v-if="errorMessage"
      class="smartqa-jsonrule-alert"
      type="warning"
      show-icon
      :message="errorMessage"
    >
      <template #description>
        <div v-if="externalErrorItems.length" class="external-sync-error-list">
          <div v-for="item in externalErrorItems" :key="item.key" class="external-sync-error-item">
            <strong>{{ item.title }}</strong>
            <span>{{ item.reason }}</span>
            <small v-if="item.nextAction">下一步：{{ item.nextAction }}</small>
          </div>
        </div>
        <span v-else>请根据提示检查本体、映射或问数目标配置后重新检查。</span>
      </template>
    </a-alert>

    <a-alert
      v-for="(warningItem, warningIndex) in previewWarnings"
      :key="`warning-${warningIndex}`"
      class="smartqa-jsonrule-alert"
      type="info"
      show-icon
      :message="warningItem"
    />

    <section class="smartqa-jsonrule-format">
      <span>ontomap 格式</span>
      <a-radio-group
        v-model:value="selectedJsonRuleFormat"
        :disabled="syncLoading"
        @change="handleJsonRuleFormatChange"
      >
        <a-radio-button value="standard">标准模式</a-radio-button>
        <a-radio-button value="passthrough">数据库直连</a-radio-button>
      </a-radio-group>
      <p>{{ selectedJsonRuleFormat === 'standard'
        ? '图谱口径：使用 M3/ONN 的命名空间类路径与图谱关系；每个类恰好一个主键。'
        : '直连口径：使用数据库物理表名、物理字段，以及主键/外键连接字段（关系 join = fromField → toField），不添加 M3 命名空间前缀。问数系统需连接对应数据库。' }}</p>
    </section>

    <a-alert
      v-if="selectedJsonRuleFormat === 'standard' && hasSqlDataBackend"
      class="smartqa-jsonrule-alert"
      type="warning"
      show-icon
      message="检测到项目配置了 PostgreSQL/MySQL 数据目标"
      description="如果问数系统查询的是该数据库，请选择“数据库直连”。标准模式会把类名发布成 /命名空间/类名，数据库中的数据无法被问数按物理表关联。"
    />

    <section class="smartqa-jsonrule-summary">
      <div v-if="selectedJsonRuleFormat === 'standard'" class="smartqa-jsonrule-namespace-card">
        <span>命名空间</span>
        <a-select
          v-model:value="selectedNamespaceId"
          class="smartqa-jsonrule-namespace-select"
          :loading="namespaceLoading"
          :disabled="namespaceLoading || namespaces.length === 0"
          placeholder="选择命名空间"
          @change="loadPreview"
        >
          <a-select-option
            v-for="ns in namespaces"
            :key="ns.id"
            :value="ns.id"
          >
            {{ ns.display_name || ns.name }}
          </a-select-option>
        </a-select>
        <em>{{ selectedNamespaceName || preview?.namespace || '暂无可选命名空间' }}</em>
      </div>
      <div>
        <span>对象</span>
        <strong>{{ summary.class_count || 0 }}</strong>
      </div>
      <div>
        <span>属性</span>
        <strong>{{ summary.attribute_count || summary.attr_count || 0 }}</strong>
      </div>
      <div>
        <span>关系</span>
        <strong>{{ summary.relationship_count || summary.relation_count || 0 }}</strong>
      </div>
      <div>
        <span>目标</span>
        <strong>{{ preview?.target?.name || '-' }}</strong>
      </div>
      <div v-if="summary.query_table_count > summary.class_count">
        <span>技术联接视图（非业务对象）</span>
        <strong>{{ summary.query_table_count - summary.class_count }}</strong>
      </div>
      <div v-if="summary.query_relationship_count > summary.relationship_count">
        <span>查询联接段</span>
        <strong>{{ summary.query_relationship_count }}</strong>
      </div>
    </section>

    <section class="smartqa-jsonrule-body">
      <div class="smartqa-jsonrule-card">
        <div class="smartqa-jsonrule-card-title">
          <strong>同步说明</strong>
          <span>发布时会调用问数系统原有的 setSchema 接口。</span>
        </div>
        <ul>
          <li>ontomap 由当前项目最新本体快照生成。</li>
          <li>预览、复制、下载和推送使用当前选择的同一种 ontomap 格式。</li>
          <li>ontomap 只依赖本体模型、与数据无关，可在数据同步前独立生成、下载或推送。</li>
          <li v-if="summary.query_table_count > summary.class_count">直连格式以技术联接视图表达多对多查询路径；它不是本体对象，实际查询前需将结构与数据同步到对应数据库。</li>
          <li>认证方式沿用问数系统目标配置中的 tk/token 或账号密码。</li>
          <li>发布成功后会自动为管理员岗位补齐对象字段的数据权限。</li>
          <li>未配置问数系统目标时不会执行同步。</li>
        </ul>
      </div>

      <div class="smartqa-jsonrule-card">
        <div class="smartqa-jsonrule-card-title">
          <strong>ontomap 预览</strong>
          <span>{{ preview ? '同步前请确认对象、属性和关系数量是否符合预期。' : '点击生成预览后显示真实 ontomap。' }}</span>
        </div>
        <a-spin :spinning="previewLoading">
          <div class="smartqa-jsonrule-code-wrap">
            <a-tooltip title="复制全部 ontomap">
              <a-button
                type="text"
                class="smartqa-jsonrule-copy"
                :disabled="!jsonruleContent"
                aria-label="复制全部 ontomap"
                @click="copyJsonRule"
              >
                <CopyOutlined />
              </a-button>
            </a-tooltip>
            <pre class="smartqa-jsonrule-code">{{ previewText }}</pre>
          </div>
        </a-spin>
      </div>

      <div
        v-if="syncResult"
        class="smartqa-jsonrule-card"
      >
        <div class="smartqa-jsonrule-card-title">
          <strong>最近同步结果</strong>
          <span>{{ syncResult.completed_at || syncResult.synced_at || '-' }}</span>
        </div>
        <div class="smartqa-jsonrule-result">
          <span>状态</span>
          <strong>{{ syncStatusText }}</strong>
          <span>目标</span>
          <strong>{{ syncResult.target?.name || preview?.target?.name || '-' }}</strong>
        </div>
        <div class="smartqa-permission-summary">
          <span><em>新增授权</em><strong>{{ permissionCounts.create || 0 }}</strong></span>
          <span><em>更新授权</em><strong>{{ permissionCounts.update || 0 }}</strong></span>
          <span><em>无需变更</em><strong>{{ permissionCounts.skip || 0 }}</strong></span>
          <span :class="{ failed: permissionCounts.fail }"><em>授权失败</em><strong>{{ permissionCounts.fail || 0 }}</strong></span>
        </div>
        <a-alert
          v-if="syncResult?.readback_report"
          class="smartqa-readback-result"
          :type="readbackReport.matched ? 'success' : 'error'"
          show-icon
          :message="readbackReport.matched ? '问数端回读校验通过' : '问数端回读校验存在差异'"
        >
          <template #description>
            <span v-if="readbackReport.matched">
              已核对 {{ readbackReport.counts?.objects || 0 }} 个对象、{{ readbackReport.counts?.attributes || 0 }} 个属性和 {{ readbackReport.counts?.relationships || 0 }} 个关系。
            </span>
            <div v-else class="smartqa-readback-differences">
              <span v-for="item in readbackDifferences.slice(0, 6)" :key="`${item.group}-${item.identity}-${item.kind}`">
                {{ item.message }}
              </span>
              <small v-if="readbackDifferences.length > 6">另有 {{ readbackDifferences.length - 6 }} 项差异</small>
            </div>
          </template>
        </a-alert>
      </div>
    </section>
  </section>
</template>

<script setup>
import { computed, onMounted, ref, watch } from 'vue'
import { CopyOutlined, DownloadOutlined } from '@ant-design/icons-vue'
import { useRoute } from 'vue-router'
import { message } from 'ant-design-vue'
import request from '@/utils/request'
import { useProjectStore } from '@/stores/project'

const projectStore = useProjectStore()
const route = useRoute()
const preview = ref(null)
const syncResult = ref(null)
const previewLoading = ref(false)
const syncLoading = ref(false)
const namespaceLoading = ref(false)
const externalLoading = ref(false)
const externalApplyLoading = ref(false)
const externalSync = ref(null)
const externalErrorDetail = ref(null)
const errorMessage = ref('')
const namespaces = ref([])
const projectTargets = ref([])
const selectedNamespaceId = ref(null)
const selectedJsonRuleFormat = ref(scalarQueryValue(route.query.jsonrule_format) === 'passthrough' ? 'passthrough' : 'standard')
let previewRequestVersion = 0

function scalarQueryValue(value) {
  return Array.isArray(value) ? value[0] : value
}

// 透传模式已下线（2026-10-10）：不再有「透传工作台不可变产物」这一来源，
// ontomap 一律由当前项目本体快照 / 发布计划生成；jsonrule_format 轴保留。

const summary = computed(() => preview.value?.summary || {})
const hasSqlDataBackend = computed(() => projectTargets.value.some(item => {
  const type = String(item?.target_type || '').toLowerCase()
  return ['postgresql', 'mysql', 'dm', 'dameng'].includes(type)
    || String(item?.config?.category || '').toLowerCase() === 'database'
}))
const permissionReport = computed(() => syncResult.value?.data_permission_report || {})
const permissionCounts = computed(() => permissionReport.value?.counts || {})
const readbackReport = computed(() => syncResult.value?.readback_report || {})
const readbackDifferences = computed(() => Array.isArray(readbackReport.value?.differences) ? readbackReport.value.differences : [])
const syncStatusText = computed(() => permissionCounts.value.fail ? '部分权限授权失败' : '同步完成')
const selectedNamespace = computed(() => namespaces.value.find(ns => Number(ns.id) === Number(selectedNamespaceId.value)))
const selectedNamespaceName = computed(() => selectedNamespace.value?.name || '')
const ontologyId = computed(() => Number(route.query.ontologyId || route.query.ontology_id || preview.value?.ontology_id || 0))
const externalDiff = computed(() => externalSync.value?.diff || {})
const externalConflictCount = computed(() => externalDiff.value.conflicts?.length || 0)
const externalChangeCount = computed(() => (externalDiff.value.remote_only?.length || 0) + (externalDiff.value.remote_deleted?.length || 0))
const externalSyncMessage = computed(() => externalConflictCount.value
  ? `发现 ${externalConflictCount.value} 项本地与问数同时修改的冲突`
  : externalChangeCount.value
    ? `发现 ${externalChangeCount.value} 项问数本体更新`
    : '问数系统与当前本体一致')
const externalSyncDescription = computed(() => externalConflictCount.value
  ? '请先在本体建模工作台核对同一对象或属性的两边修改，系统不会自动覆盖。'
  : externalChangeCount.value
    ? '可应用的新增、描述修改和安全删除会进入本体工作区，并生成新的本体修订。'
    : '没有需要回写到本体建模工作区的变更。')
const externalChangeItems = computed(() => {
  const diff = externalDiff.value
  const rows = [...(diff.remote_only || []), ...(diff.remote_deleted || [])]
  return rows.map((item, index) => {
    const identity = String(item.identity || '').trim()
    const kind = String(item.kind || '').trim()
    const changeType = String(item.change_type || '').trim()
    const kindLabel = kind === 'class' ? '对象' : kind === 'attribute' ? '属性' : kind === 'relationship' ? '关系' : '变更'
    const changeLabel = changeType === 'add' ? '新增' : changeType === 'modify' ? '修改' : changeType === 'delete' ? '删除' : '变更'
    const nameZh = String(item.name_zh || '').trim()
    const technicalKey = externalTechnicalKey(identity)
    const changes = Array.isArray(item.changes) ? item.changes : []
    return {
      key: `${identity}-${index}`,
      target: nameZh || technicalKey || '未命名变更',
      technicalKey,
      kind,
      kindLabel,
      changeType,
      changeLabel,
      changes: changes.map(change => ({
        ...change,
        oldText: externalValueText(change.old),
        newText: externalValueText(change.new),
      })),
    }
  })
})

function externalTechnicalKey(identity) {
  const text = String(identity || '').trim()
  if (text.startsWith('relationship:')) return text.slice('relationship:'.length)
  if (text.includes('.attribute:')) return text.split('.attribute:')[1]
  if (text.startsWith('class:')) return text.slice('class:'.length)
  return text
}

function externalValueText(value) {
  if (value === null || value === undefined || value === '') return '空'
  return String(value)
}
const externalErrorItems = computed(() => {
  const detail = externalErrorDetail.value
  if (!detail || typeof detail !== 'object') return []
  const blockers = Array.isArray(detail.blockers) ? detail.blockers : []
  const conflicts = Array.isArray(detail.conflicts) ? detail.conflicts : []
  return [...blockers, ...conflicts].map((item, index) => {
    const identity = String(item.identity || item.target || '').trim()
    const impact = item.impact && typeof item.impact === 'object' ? item.impact : {}
    const impactText = [
      impact.field_mapping_count ? `字段映射 ${impact.field_mapping_count} 条` : '',
      impact.rule_node_count ? `规则节点 ${impact.rule_node_count} 个` : '',
      impact.non_empty_tables?.length ? `有数据来源表 ${impact.non_empty_tables.length} 张` : '',
    ].filter(Boolean).join('；')
    return {
      key: `${identity}-${index}`,
      title: identity || `第 ${index + 1} 项问题`,
      reason: [String(item.reason || item.message || '存在本地与问数系统的变更冲突').trim(), impactText].filter(Boolean).join('；'),
      nextAction: conflicts.length && !blockers.length
        ? '回到本体建模工作台核对两边修改后，再重新检查。'
        : '先处理引用、数据或配置问题，再重新检查问数更新。',
    }
  })
})
const jsonruleContent = computed(() => (
  // 优先用后端返回的 text_content（与真实推送问数的 ontomap 同一份、且已按后端口径
  // 统一序列化），保证预览、复制、下载三处内容一致；仅在缺失时回退到前端重新序列化。
  preview.value?.text_content
    ? preview.value.text_content
    : (preview.value?.jsonrule ? JSON.stringify(preview.value.jsonrule, null, 2) : '')
))
const previewText = computed(() => jsonruleContent.value || '暂无预览内容')
const previewWarnings = computed(() => (
  Array.isArray(preview.value?.warnings) ? preview.value.warnings.filter(item => item && String(item).trim()) : []
))

function currentProjectId() {
  return Number(route.query.projectId || route.query.project_id || projectStore.currentProjectId || localStorage.getItem('currentProjectId') || 0)
}

function buildJsonRuleRequestParams(projectId) {
  return {
    project_id: projectId,
    jsonrule_format: selectedJsonRuleFormat.value,
    ...(selectedJsonRuleFormat.value === 'standard' && selectedNamespaceId.value ? { namespace_id: selectedNamespaceId.value } : {}),
  }
}

function copyJsonRuleWithFallback() {
  const textarea = document.createElement('textarea')
  textarea.value = jsonruleContent.value
  textarea.setAttribute('readonly', '')
  textarea.style.position = 'fixed'
  textarea.style.top = '-9999px'
  textarea.style.opacity = '0'
  document.body.appendChild(textarea)
  textarea.select()
  const copied = document.execCommand('copy')
  document.body.removeChild(textarea)
  if (!copied) throw new Error('clipboard_copy_failed')
}

async function copyJsonRule() {
  if (!jsonruleContent.value) return
  try {
    if (typeof navigator !== 'undefined' && navigator.clipboard?.writeText) {
      await navigator.clipboard.writeText(jsonruleContent.value)
    } else {
      copyJsonRuleWithFallback()
    }
    message.success('ontomap 全部内容已复制')
  } catch {
    message.error('复制 ontomap 失败，请检查浏览器剪贴板权限')
  }
}

function downloadJsonRule() {
  if (!jsonruleContent.value) return
  const filename = preview.value?.filename || 'ontomap.json'
  const blob = new Blob([jsonruleContent.value], { type: 'application/json;charset=utf-8' })
  const url = URL.createObjectURL(blob)
  const anchor = document.createElement('a')
  anchor.href = url
  anchor.download = filename
  document.body.appendChild(anchor)
  anchor.click()
  document.body.removeChild(anchor)
  URL.revokeObjectURL(url)
  message.success(`${filename} 已下载`)
}

async function fetchNamespaces() {
  const projectId = currentProjectId()
  if (!projectId) return
  namespaceLoading.value = true
  try {
    const res = await request({
      url: `/v1/projects/${projectId}/namespaces`,
      method: 'get',
      silentError: true,
    })
    namespaces.value = Array.isArray(res?.items) ? res.items : []
    if (!selectedNamespaceId.value && namespaces.value.length) {
      const defaultNamespace = namespaces.value.find(ns => ns.is_default) || namespaces.value[0]
      selectedNamespaceId.value = defaultNamespace.id
    }
  } catch (err) {
    namespaces.value = []
    errorMessage.value = err?.message || '命名空间加载失败'
  } finally {
    namespaceLoading.value = false
  }
}

async function fetchProjectTargets() {
  const projectId = currentProjectId()
  if (!projectId) return
  try {
    const res = await request({
      url: '/v1/application/targets',
      method: 'get',
      params: { project_id: projectId },
      silentError: true,
    })
    projectTargets.value = Array.isArray(res?.items) ? res.items : []
  } catch {
    projectTargets.value = []
  }
}

function applyProjectDefaultFormat() {
  const requested = String(scalarQueryValue(route.query.jsonrule_format) || '').trim().toLowerCase()
  if (requested === 'standard' || requested === 'passthrough') {
    selectedJsonRuleFormat.value = requested
    return
  }
  // PostgreSQL/MySQL 问数读取的是物理表；不能默认推 M3 的 /namespace/class。
  selectedJsonRuleFormat.value = hasSqlDataBackend.value ? 'passthrough' : 'standard'
}

async function loadPreview() {
  const projectId = currentProjectId()
  if (!projectId) {
    message.warning('请先选择项目')
    return
  }
  const requestVersion = ++previewRequestVersion
  preview.value = null
  previewLoading.value = true
  errorMessage.value = ''
  try {
    const result = await request({
      url: '/v1/application/ontology-sync/jsonrule/preview',
      method: 'get',
      params: buildJsonRuleRequestParams(projectId),
      silentError: true,
    })
    if (requestVersion === previewRequestVersion) preview.value = result
  } catch (err) {
    if (requestVersion === previewRequestVersion) {
      errorMessage.value = err?.message || 'ontomap 预览生成失败'
    }
  } finally {
    if (requestVersion === previewRequestVersion) previewLoading.value = false
  }
}

function handleJsonRuleFormatChange() {
  syncResult.value = null
  externalSync.value = null
  externalErrorDetail.value = null
  return loadPreview()
}

async function runSync() {
  const projectId = currentProjectId()
  if (!projectId) {
    message.warning('请先选择项目')
    return
  }
  if (!preview.value || previewLoading.value || preview.value.jsonrule_format !== selectedJsonRuleFormat.value) return
  syncLoading.value = true
  errorMessage.value = ''
  try {
    syncResult.value = await request({
      url: '/v1/application/ontology-sync/jsonrule/run',
      method: 'post',
      params: buildJsonRuleRequestParams(projectId),
      silentError: true,
    })
    if (permissionCounts.value.fail) {
      message.warning('ontomap 已同步，部分数据权限授权失败')
    } else {
      message.success('ontomap 与数据权限已同步')
    }
    await loadPreview()
  } catch (err) {
    errorMessage.value = err?.message || 'ontomap 同步失败'
  } finally {
    syncLoading.value = false
  }
}

async function inspectExternalUpdates() {
  if (selectedJsonRuleFormat.value !== 'standard') return
  const projectId = currentProjectId()
  if (!projectId || !ontologyId.value || !selectedNamespaceName.value) {
    message.warning('请先选择项目、本体和命名空间')
    return
  }
  externalLoading.value = true
  errorMessage.value = ''
  externalErrorDetail.value = null
  try {
    externalSync.value = await request({
      url: '/v1/application/ontology-sync/jsonrule/external/inspect',
      method: 'post',
      params: {
        project_id: projectId,
        ontology_id: ontologyId.value,
        namespace: selectedNamespaceName.value,
      },
      silentError: true,
    })
  } catch (err) {
    errorMessage.value = err?.message || '检查问数更新失败'
    externalErrorDetail.value = err?.apiDetail || null
  } finally {
    externalLoading.value = false
  }
}

async function applyExternalUpdates() {
  const projectId = currentProjectId()
  externalApplyLoading.value = true
  errorMessage.value = ''
  externalErrorDetail.value = null
  try {
    await request({
      url: '/v1/application/ontology-sync/jsonrule/external/apply',
      method: 'post',
      params: {
        project_id: projectId,
        ontology_id: ontologyId.value,
        namespace: selectedNamespaceName.value,
      },
      silentError: true,
    })
    message.success('问数更新已应用，本体工作区已刷新')
    await inspectExternalUpdates()
    await loadPreview()
  } catch (err) {
    errorMessage.value = err?.message || '应用问数更新失败'
    externalErrorDetail.value = err?.apiDetail || null
  } finally {
    externalApplyLoading.value = false
  }
}

onMounted(async () => {
  await fetchProjectTargets()
  applyProjectDefaultFormat()
  await fetchNamespaces()
  await loadPreview()
  const shouldInspectExternal = String(scalarQueryValue(route.query.externalSync) || '') === '1'
  if (shouldInspectExternal) await inspectExternalUpdates()
})

watch(
  () => [route.query.jsonrule_format],
  () => {
    applyProjectDefaultFormat()
    void handleJsonRuleFormatChange()
  },
)
</script>

<style scoped>
.smartqa-jsonrule-page {
  min-height: 100%;
  display: grid;
  grid-template-columns: minmax(0, 1fr);
  gap: 14px;
  align-content: start;
  /* 页面留白由宿主卡片给一次（对齐主系统「页面与列表布局规范」）。 */
  padding: 0;
  background: transparent;
  color: #0f172a;
}

.smartqa-jsonrule-header {
  /* 窄栏修正（2026-10-11）：原来标题与 4 个动作挤在一行，右侧动作会被卡片
     `overflow:hidden` 直接裁掉（真机截图里「推送 ontomap」只剩半个）。
     改成两行：标题一行、动作一行；动作自身可折行，任何宽度都不会被裁。 */
  display: grid;
  gap: 10px;
  min-width: 0;
}

.smartqa-jsonrule-header span {
  color: #64748b;
  font-size: 12px;
  font-weight: 700;
}

.smartqa-jsonrule-header h2 {
  margin: 2px 0 0;
  color: #0f172a;
  font-size: 20px;
  font-weight: 780;
}

.smartqa-jsonrule-actions {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
}

.smartqa-jsonrule-alert {
  border-radius: 8px;
}

.external-sync-description {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
}

.external-sync-error-list {
  display: grid;
  gap: 8px;
  max-height: 220px;
  overflow-y: auto;
}

.external-sync-error-item {
  display: grid;
  gap: 2px;
  padding: 8px 10px;
  border: 1px solid #fde68a;
  border-radius: 6px;
  background: #fffbeb;
}

.external-sync-error-item strong {
  color: #92400e;
}

.external-sync-error-item small {
  color: #78350f;
}

.external-sync-changes {
  margin-top: -6px;
  border: 1px solid #e2e8f0;
  border-radius: 8px;
  background: #fff;
}

.external-sync-change-list {
  display: grid;
  gap: 6px;
}

.external-sync-change-item {
  display: grid;
  grid-template-columns: 42px 44px minmax(140px, 0.32fr) minmax(0, 1fr);
  align-items: center;
  gap: 8px;
  min-height: 36px;
  padding: 6px 8px;
  border-bottom: 1px solid #f1f5f9;
  font-size: 12px;
}

.change-kind {
  color: #64748b;
  font-size: 11px;
  text-align: center;
  border: 1px solid #e2e8f0;
  border-radius: 4px;
  padding: 1px 4px;
  background: #f8fafc;
}

.change-main {
  display: grid;
  gap: 1px;
  min-width: 0;
}

.change-main strong {
  overflow: hidden;
  color: #0f172a;
  font-weight: 600;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.change-main small {
  overflow: hidden;
  color: #94a3b8;
  font-size: 11px;
  font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.change-fields {
  display: flex;
  flex-wrap: wrap;
  gap: 6px 12px;
}

.change-field {
  display: inline-flex;
  align-items: center;
  gap: 4px;
}

.change-field em {
  color: #64748b;
  font-style: normal;
}

.change-field del {
  color: #b91c1c;
  background: #fee2e2;
  border-radius: 3px;
  padding: 0 3px;
  text-decoration: none;
}

.change-field ins {
  color: #166534;
  background: #dcfce7;
  border-radius: 3px;
  padding: 0 3px;
  text-decoration: none;
}

.change-field b {
  color: #94a3b8;
  font-weight: 500;
}

.change-type {
  font-size: 11px;
  text-align: center;
  border-radius: 4px;
  padding: 2px 4px;
}

.change-type--add { color: #166534; background: #dcfce7; }
.change-type--modify { color: #4338CA; background: #E0E7FF; }
.change-type--delete { color: #b91c1c; background: #fee2e2; }

/* .smartqa-jsonrule-source-alert（透传产物来源提示条）已随透传模式删除（2026-10-10）。 */

.smartqa-jsonrule-format {
  display: grid;
  justify-items: start;
  gap: 10px;
  padding: 14px;
  border: 1px solid #e2e8f0;
  border-radius: 8px;
  background: #fff;
}

.smartqa-jsonrule-format > span {
  color: #334155;
  font-size: 13px;
  font-weight: 600;
}

.smartqa-jsonrule-format p {
  margin: 0;
  color: #64748b;
  font-size: 12px;
}

.smartqa-jsonrule-summary {
  display: grid;
  grid-template-columns: repeat(5, minmax(0, 1fr));
  gap: 10px;
}

.smartqa-jsonrule-summary > div {
  min-width: 0;
  display: grid;
  gap: 4px;
  padding: 12px;
  border: 1px solid #e2e8f0;
  border-radius: 8px;
  background: #ffffff;
}

.smartqa-jsonrule-summary span {
  color: #64748b;
  font-size: 12px;
}

.smartqa-jsonrule-summary strong {
  min-width: 0;
  overflow: hidden;
  color: #0f172a;
  font-size: 16px;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.smartqa-jsonrule-namespace-card {
  align-content: start;
}

.smartqa-jsonrule-namespace-select {
  width: 100%;
}

.smartqa-jsonrule-namespace-card :deep(.ant-select-selector) {
  min-height: 34px;
  border-color: #dbe3ef !important;
  border-radius: 8px !important;
}

.smartqa-jsonrule-namespace-card em {
  overflow: hidden;
  color: #64748b;
  font-size: 11px;
  font-style: normal;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.smartqa-jsonrule-body {
  display: grid;
  grid-template-columns: minmax(0, 1fr);
  gap: 12px;
}

.smartqa-jsonrule-card {
  min-width: 0;
  display: grid;
  /* 单列 minmax(0,1fr)：grid 的 auto 列会按子项 max-content 撑宽，
     卡片标题里那行长文案会把整张卡顶出宿主卡片（真机实测溢出 47px）。 */
  grid-template-columns: minmax(0, 1fr);
  gap: 10px;
  padding: 14px;
  border: 1px solid #e2e8f0;
  border-radius: 8px;
  background: #ffffff;
}

.smartqa-jsonrule-card-title {
  min-width: 0;
  display: flex;
  flex-wrap: wrap;
  align-items: baseline;
  justify-content: space-between;
  gap: 4px 12px;
}

.smartqa-jsonrule-card-title strong {
  color: #0f172a;
  font-size: 14px;
  font-weight: 750;
}

.smartqa-jsonrule-card-title span {
  /* 中文无空格：不给 overflow-wrap 时 min-content 就是整句，会把卡片顶出横向溢出。 */
  min-width: 0;
  flex: 1 1 220px;
  overflow-wrap: anywhere;
  color: #64748b;
  font-size: 12px;
  text-align: right;
}

.smartqa-jsonrule-card ul {
  margin: 0;
  padding-left: 18px;
  color: #475569;
  font-size: 13px;
  line-height: 24px;
}

.smartqa-jsonrule-code-wrap {
  position: relative;
  min-width: 0;
}

.smartqa-jsonrule-copy {
  position: absolute;
  z-index: 1;
  top: 8px;
  right: 8px;
  display: flex !important;
  align-items: center;
  justify-content: center;
  width: 32px;
  height: 32px;
  padding: 0;
  border: 1px solid rgb(148 163 184 / 35%);
  border-radius: 6px;
  color: #cbd5e1;
  background: rgb(30 41 59 / 88%);
}

.smartqa-jsonrule-copy:not(:disabled):hover {
  color: #ffffff;
  border-color: rgb(148 163 184 / 60%);
  background: #334155;
}

.smartqa-jsonrule-code {
  min-height: 220px;
  max-height: 420px;
  overflow: auto;
  margin: 0;
  padding: 44px 12px 12px;
  border: 1px solid #e2e8f0;
  border-radius: 8px;
  background: #0f172a;
  color: #e2e8f0;
  font-size: 12px;
  line-height: 18px;
}

.smartqa-jsonrule-result {
  display: grid;
  grid-template-columns: auto minmax(0, 1fr) auto minmax(0, 1fr);
  gap: 8px 12px;
  color: #475569;
  font-size: 13px;
}

.smartqa-jsonrule-result strong {
  color: #0f172a;
}

.smartqa-permission-summary {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 8px;
}

.smartqa-permission-summary > span {
  display: grid;
  gap: 2px;
  padding: 9px 10px;
  border: 1px solid #e2e8f0;
  border-radius: 6px;
  background: #f8fafc;
}

.smartqa-permission-summary em {
  color: #64748b;
  font-size: 11px;
  font-style: normal;
}

.smartqa-permission-summary strong {
  color: #0f172a;
  font-size: 16px;
}

.smartqa-permission-summary .failed strong {
  color: #dc2626;
}

.smartqa-readback-result {
  margin-top: 2px;
}

.smartqa-readback-differences {
  display: grid;
  gap: 3px;
}

.smartqa-readback-differences small {
  color: #64748b;
}

@media (max-width: 900px) {
  .smartqa-jsonrule-header {
    align-items: flex-start;
    flex-direction: column;
  }

  .smartqa-jsonrule-summary {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }

  .smartqa-permission-summary {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
}
</style>

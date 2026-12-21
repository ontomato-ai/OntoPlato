<template>
  <!--
    目标系统没有独立页面：只作为「数据同步 → 概览」页里的内嵌区块渲染
    （StartSyncV2.vue 的「目标系统」section）。不要再加 routed 页面。
  -->
  <section class="sync-v2-page" :class="{ 'is-embedded': embedded }">
    <header v-if="!embedded" class="v2-page-head">
      <div>
        <h2>目标系统</h2>
        <p>一个项目可以有多个目标，也可以有多个同类型目标；数据目标与问数语义目标分开管理。</p>
      </div>
      <a-space>
        <a-button size="small" :loading="loading" @click="load">刷新</a-button>
        <a-button type="primary" size="small" @click="openAdd">添加目标</a-button>
      </a-space>
    </header>

    <a-alert
      v-if="semanticHint"
      type="info"
      show-icon
      class="v2-alert"
      message="这里配置问数语义目标"
      description="问数系统用于接收 ontomap、业务术语和业务知识；它不影响对象/关系数据发布。"
    >
      <template #action>
        <a-button size="small" type="primary" @click="openAdd('smart_qa')">添加问数目标</a-button>
      </template>
    </a-alert>

    <a-alert v-if="error" type="error" show-icon :message="error" class="v2-alert">
      <template #action>
        <a-button type="link" size="small" @click="load">重试</a-button>
      </template>
    </a-alert>

    <a-spin :spinning="loading">
      <a-empty v-if="!targets.length && !loading" description="还没有目标系统">
        <a-button type="primary" @click="openAdd">添加目标</a-button>
      </a-empty>

      <template v-else>
        <div class="target-compact-table">
          <div class="target-compact-head">
            <span>目标</span>
            <span>类型</span>
            <span>连接</span>
            <span>结构</span>
            <span>状态</span>
            <span>操作</span>
          </div>
          <div v-for="target in flatTargets" :key="target.id" class="target-compact-row">
            <div class="target-compact-name">
              <span class="target-compact-dot" :class="{ 'is-ok': target.status === 'ready' || target.is_active !== false }" />
              <strong :title="target.name || target.target_key">{{ target.name || target.target_key || `目标 #${target.id}` }}</strong>
              <a-tag v-if="target.is_primary" color="blue">主</a-tag>
              <a-tag v-if="isDefaultTarget(target)" color="purple">默认</a-tag>
            </div>
            <span class="target-compact-type">{{ targetMeta(target).label }}</span>
            <span class="target-compact-endpoint" :title="targetEndpointText(target)">{{ targetEndpointText(target) }}</span>
            <div class="target-compact-structure">
              <template v-if="isDatabaseTarget(target)">
                <a-tooltip :title="structureHint(target)">
                  <a-tag :color="structureTag(target).color">{{ structureTag(target).label }}</a-tag>
                </a-tooltip>
                <a
                  v-if="['upgrade_required', 'manual_review', 'unreachable'].includes(structureById[target.id]?.status)"
                  class="target-compact-upgrade"
                  @click="handleStructureIssue(target, structureById[target.id])"
                >{{ structureById[target.id]?.status === 'upgrade_required' ? '升级' : '查看原因' }}</a>
                <a class="target-compact-history" @click="openMigrations(target)">记录</a>
              </template>
              <span v-else class="target-compact-na">—</span>
            </div>
            <a-tag :color="targetStatus(target).color">{{ targetStatus(target).label }}</a-tag>
            <TargetActions
              compact
              :testing="testingId === target.id"
              :show-data-sync="!isSemanticTarget(target) && targetMeta(target).group !== 'file'"
              :show-semantic-sync="isSemanticTarget(target)"
              @sync="go('/start/data', target.id)"
              @semantic="go('/start/semantic', target.id)"
              :show-indexes="isDatabaseTarget(target)"
              @test="testTarget(target)"
              @edit="openEdit(target)"
              @delete="deleteTarget(target)"
              @indexes="openIndexes(target)"
            />
          </div>
        </div>
      </template>

    </a-spin>

    <TargetStructureReviewModal
      :open="structureReviewOpen"
      :target="structureReviewTarget || {}"
      :report="structureReviewReport"
      :loading="structureReviewLoading"
      @close="structureReviewOpen = false"
      @recheck="recheckStructureReview"
    />

    <a-modal v-model:open="migrationOpen" title="结构迁移记录" :footer="null" width="720px">
      <a-empty v-if="!migrationRows.length" description="还没有迁移记录" />
      <div v-for="row in migrationRows" :key="row.id" class="migration-record">
        <div class="migration-record-head">
          <a-tag :color="row.status === 'applied' ? 'green' : row.status === 'pending' ? 'orange' : 'red'">
            {{ row.status === 'applied' ? '已执行' : row.status === 'pending' ? '执行中/中断' : '失败' }}
          </a-tag>
          <span class="migration-record-time">{{ row.created_at }}</span>
          <span class="migration-record-schema">{{ row.schema }}</span>
        </div>
        <div v-if="row.error" class="migration-record-error">{{ row.error }}</div>
        <ul class="migration-record-list">
          <li v-for="(step, index) in row.applied" :key="index">{{ step.sql || step.action }}</li>
        </ul>
        <details v-if="row.backup && Object.keys(row.backup).length">
          <summary>回滚语句（备份）</summary>
          <pre class="migration-record-backup">{{ formatBackup(row.backup) }}</pre>
        </details>
      </div>
    </a-modal>

    <TargetIndexDrawer
      v-model:open="indexOpen"
      :project-id="projectId"
      :target="indexTarget"
      @refresh="load"
      @edit="openEdit(indexTarget)"
      @publish="goPublish"
    />

    <AddTargetModal
      v-model:open="addOpen"
      :project-id="projectId"
      :has-targets="targets.length > 0"
      :target="editingTarget"
      :preset-type="presetType"
      @saved="onTargetSaved"
    />
  </section>
</template>

<script setup>
import { computed, onMounted, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { message, Modal } from 'ant-design-vue'
import { useProjectStore } from '@/stores/project'
import api from '@/api'
import {
  isDefaultTarget,
  isSemanticTarget,
  targetEndpointText,
  targetMeta,
  targetStatus,
  unwrap,
} from './v2Utils.js'
import AddTargetModal from './AddTargetModal.vue'
import TargetActions from './TargetActions.vue'
import TargetIndexDrawer from './TargetIndexDrawer.vue'
import TargetStructureReviewModal from './TargetStructureReviewModal.vue'

const props = defineProps({
  /** 嵌入概览页时不渲染自己的页头，由概览统一提供标题和操作 */
  embedded: { type: Boolean, default: false },
})
const emit = defineEmits(['changed'])

const route = useRoute()
const router = useRouter()
const projectStore = useProjectStore()
const projectId = computed(() => Number(projectStore.currentProjectId || 0) || null)

const loading = ref(false)
const error = ref('')
const targets = ref([])
const testingId = ref(null)

const addOpen = ref(false)
const editingTarget = ref(null)
const presetType = ref('')
const indexOpen = ref(false)
const indexTarget = ref(null)
const groups = computed(() => {
  const graph = targets.value.filter(item => ['m3', 'onn'].includes(String(item.target_type || '').toLowerCase()))
  const semantic = targets.value.filter(isSemanticTarget)
  const database = targets.value.filter(item => {
    const type = String(item.target_type || '').toLowerCase()
    return ['postgresql', 'mysql', 'dm'].includes(type)
      || String(item.config?.category || '').toLowerCase() === 'database'
  })
  const other = targets.value.filter(item => !graph.includes(item) && !semantic.includes(item) && !database.includes(item))
  return [
    { key: 'semantic', label: '问数语义目标', items: semantic },
    { key: 'graph', label: 'ONN / M3 图谱目标', items: graph },
    { key: 'database', label: '数据目标（数据库）', items: database },
    { key: 'other', label: '其他扩展目标', items: other },
  ].filter(group => group.items.length)
})
const flatTargets = computed(() => groups.value.flatMap(group => group.items))

function go(path, targetId) {
  const query = { ...route.query }
  if (targetId) query.target = String(targetId)
  router.push({ path, query }).catch(() => {})
}

function openAdd(type = '') {
  presetType.value = type
  editingTarget.value = null
  addOpen.value = true
}

async function onTargetSaved() {
  await load()
  emit('changed')
}

defineExpose({ openAdd, load, handleStructureIssue })

function openEdit(target) {
  editingTarget.value = target
  addOpen.value = true
}

function isDatabaseTarget(target) {
  return ['postgresql', 'mysql', 'dm'].includes(String(target?.target_type || '').toLowerCase())
}

function openIndexes(target) {
  indexTarget.value = target
  indexOpen.value = true
}

function goPublish() {
  // 目标库里还没有平台表时，直接带去数据发布，而不是让用户自己找入口。
  go('/start/data', indexTarget.value?.id)
}

async function deleteTarget(target) {
  try {
    await api.application.deleteTarget(projectId.value, target.id)
    message.success('目标已删除')
    await load()
    emit('changed')
  } catch (error) {
    const detail = error?.apiDetail || error?.response?.data?.detail
    if (detail?.code === 'target_in_use') {
      Modal.confirm({
        title: '删除有历史记录的目标？',
        content: `${detail.message || `该目标已有 ${detail.usage_count || '多'} 条同步记录`}。删除后历史记录将找不到该目标，建议改为停用。`,
        okText: '仍然删除',
        okType: 'danger',
        cancelText: '取消',
        onOk: async () => {
          await api.application.deleteTarget(projectId.value, target.id, { force: true })
          message.success('目标已删除')
          await load()
          emit('changed')
        },
      })
      return
    }
    message.error(error?.message || '目标删除失败')
  }
}

async function testTarget(target) {
  testingId.value = target.id
  try {
    const payload = unwrap(await api.application.testTarget(projectId.value, target.id))
    message.success(`连接测试通过${payload?.latency_ms ? `（${payload.latency_ms}ms）` : ''}`)
    await load()
  } catch (err) {
    message.error(err?.message || '连接测试失败')
  } finally {
    testingId.value = null
  }
}

async function load() {
  if (!projectId.value) return
  loading.value = true
  error.value = ''
  try {
    const payload = unwrap(await api.application.getTargets(projectId.value))
    let items = Array.isArray(payload?.items)
      ? payload.items
      : (Array.isArray(payload) ? payload : [])
    // 与一键同步页一致：平台域已有数据源时无需手工添加目标
    if (!items.some(item => ['postgresql', 'mysql', 'dm'].includes(String(item.target_type || '').toLowerCase()))) {
      try {
        const ensured = unwrap(await api.application.ensurePlatformTarget(projectId.value))
        if (ensured?.id && !items.some(item => item.id === ensured.id)) items = [...items, ensured]
        else if (ensured?.id) items = items.map(item => item.id === ensured.id ? ensured : item)
      } catch { /* 未配置平台数据源时使用普通添加入口 */ }
    }
    targets.value = items
    loadStructures()
  } catch (err) {
    error.value = err?.message || '目标系统加载失败'
  } finally {
    loading.value = false
  }
}

// 结构预检是异步的：先渲染目标列表，再逐个补「结构」列，不让它拖慢首屏。
const structureById = ref({})
const structureLoading = ref({})

async function loadStructures(targetsToCheck = null) {
  const rows = (targetsToCheck || targets.value).filter(isDatabaseTarget)
  await Promise.all(rows.map(async (target) => {
    structureLoading.value = { ...structureLoading.value, [target.id]: true }
    try {
      const report = unwrap(await api.application.targetStructurePreflight(projectId.value, target.id))
      structureById.value = { ...structureById.value, [target.id]: report || null }
    } catch (err) {
      // 静默失败会让「未检测」无法排查，至少要留在控制台。
      console.warn('structure preflight failed', target.id, err)
      structureById.value = {
        ...structureById.value,
        [target.id]: { status: 'unknown', hint: err?.message || '结构检测失败' },
      }
    } finally {
      structureLoading.value = { ...structureLoading.value, [target.id]: false }
    }
  }))
}

const migrationOpen = ref(false)
const migrationRows = ref([])

async function openMigrations(target) {
  migrationOpen.value = true
  migrationRows.value = []
  try {
    const payload = unwrap(await api.application.targetStructureMigrations(projectId.value, target.id, 5))
    migrationRows.value = payload?.items || []
  } catch (err) {
    message.error(err?.message || '迁移记录加载失败')
  }
}

function formatBackup(backup) {
  if (!backup || typeof backup !== 'object') return String(backup || '')
  return Object.entries(backup)
    .map(([name, ddl]) => `-- ${name}\n${ddl}`)
    .join('\n\n')
}

const STRUCTURE_TAGS = {
  ready: { color: 'green', label: '就绪' },
  upgrade_required: { color: 'orange', label: '需升级' },
  manual_review: { color: 'red', label: '需确认' },
  unreachable: { color: 'default', label: '未连通' },
  unsupported: { color: 'default', label: '暂不支持' },
  unknown: { color: 'default', label: '未检测' },
}

function structureTag(target) {
  const report = structureById.value[target.id]
  if (!report) return { color: 'default', label: structureLoading.value[target.id] ? '检测中' : '未检测' }
  return STRUCTURE_TAGS[report.status] || { color: 'default', label: '未检测' }
}

function structureHint(target) {
  const report = structureById.value[target.id]
  if (!report) return structureLoading.value[target.id] ? '正在检测目标结构…' : '尚未检测目标结构'
  const drift = (report.data_drift || []).filter(item => item.code === 'id_prefix_drift' || item.code === 'row_count_anomaly')
  const driftText = drift.length ? `；另有 ${drift.length} 项历史数据提示` : ''
  return `${report.hint || ''}${driftText}`
}

const structureReviewOpen = ref(false)
const structureReviewTarget = ref(null)
const structureReviewReport = computed(() => structureById.value[structureReviewTarget.value?.id] || {})
const structureReviewLoading = computed(() => Boolean(structureLoading.value[structureReviewTarget.value?.id]))

function showStructureReview(target, report) {
  structureReviewTarget.value = target
  structureById.value = { ...structureById.value, [target.id]: report }
  structureReviewOpen.value = true
}
async function recheckStructureReview() {
  const target = structureReviewTarget.value
  if (!target || !projectId.value) return
  structureLoading.value = { ...structureLoading.value, [target.id]: true }
  try {
    const report = unwrap(await api.application.targetStructurePreflight(projectId.value, target.id, true))
    structureById.value = { ...structureById.value, [target.id]: report || null }
  } catch (err) {
    structureById.value = { ...structureById.value, [target.id]: { status: 'unknown', hint: err?.message || '重新检测失败' } }
  } finally {
    structureLoading.value = { ...structureLoading.value, [target.id]: false }
  }
}
function handleStructureIssue(target, report) {
  if (report?.status === 'upgrade_required' && !report.review?.length) return upgradeStructure(target)
  if (report?.status === 'unreachable') return openEdit(target)
  showStructureReview(target, report)
}

async function upgradeStructure(target) {
  if (!projectId.value) return
  let dry
  try {
    dry = unwrap(await api.application.targetStructureMigrate(projectId.value, target.id, false))
  } catch (err) {
    const detail = err?.apiDetail || err?.response?.data?.detail
    if (detail?.code === 'target_structure_needs_review') {
      showStructureReview(target, { ...detail, hint: detail.message, status: 'manual_review' })
      return
    }
    message.error(err?.message || '结构迁移预检失败')
    return
  }
  const steps = (dry?.plan || []).filter(item => item.action !== 'deferred_to_sync')
  if (!steps.length) {
    message.info('这个目标没有需要迁移的结构')
    await loadStructures([target])
    return
  }
  Modal.confirm({
    title: `升级「${target.name || target.target_key || '目标'}」的结构`,
    content: `将执行 ${steps.length} 项结构变更（只删旧约束、放开非空，不删除数据）：\n${steps.slice(0, 8).map(item => `· ${item.sql}`).join('\n')}\n\n执行前会备份约束定义，可在同步记录里查回滚语句。`,
    okText: '开始升级',
    cancelText: '取消',
    onOk: async () => {
      try {
        await api.application.targetStructureMigrate(projectId.value, target.id, true)
        message.success('目标结构已升级，正在重新检测')
        await loadStructures([target])
        emit('changed')
      } catch (err) {
        message.error(err?.message || '结构迁移失败')
      }
    },
  })
}

const semanticHint = ref(false)

onMounted(async () => {
  await load()
  if (route.query.focus === 'semantic') {
    semanticHint.value = true
    // 消费掉跳转意图，避免之后切回来时再次出现提示。目标区块只在概览页，没有独立路由。
    const { focus, ...rest } = route.query
    router.replace({ path: '/start', query: { ...rest, manage_targets: '1' } }).catch(() => {})
  }
})
</script>

<style scoped>
.sync-v2-page {
  display: flex;
  flex-direction: column;
  gap: 14px;
}
.sync-v2-page.is-embedded {
  gap: 10px;
}
.sync-v2-page.is-embedded .v2-target-groups {
  gap: 12px;
}
.sync-v2-page.is-embedded .v2-group-head {
  margin-bottom: 6px;
}
.target-compact-table {
  overflow: hidden;
  border: 1px solid #e8ecf3;
  border-radius: 10px;
  background: #fff;
}
.target-compact-head,
.target-compact-row {
  display: grid;
  grid-template-columns: minmax(0, 1.4fr) 112px minmax(0, 1fr) 76px 72px 148px;
  align-items: center;
  gap: 10px;
}
.target-compact-head {
  padding: 7px 12px;
  background: #f8fafc;
  color: #94a3b8;
  font-size: 10px;
}
.target-compact-row {
  padding: 8px 12px;
  border-top: 1px solid #f1f5f9;
}
.target-compact-row:hover {
  background: #fafbff;
}
.target-compact-name {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 4px;
  min-width: 0;
}
.target-compact-dot {
  width: 6px;
  height: 6px;
  flex: 0 0 auto;
  border-radius: 50%;
  background: #cbd5e1;
}
.target-compact-dot.is-ok {
  background: #22c55e;
}
.target-compact-name strong {
  min-width: 0;
  overflow: hidden;
  color: #334155;
  font-size: 11.5px;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.target-compact-name :deep(.ant-tag) {
  margin-inline-end: 0;
  font-size: 9.5px;
  line-height: 16px;
}
.target-compact-type {
  color: #64748b;
  font-size: 10.5px;
  white-space: nowrap;
}
.target-compact-endpoint {
  overflow: hidden;
  color: #94a3b8;
  font-size: 10.5px;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.target-compact-structure {
  display: flex;
  align-items: center;
  gap: 6px;
  white-space: nowrap;
}
.target-compact-structure :deep(.ant-tag) {
  margin-inline-end: 0;
  font-size: 10px;
  line-height: 16px;
}
.target-compact-upgrade {
  color: var(--color-primary, #2563eb);
  font-size: 11px;
  cursor: pointer;
}
.target-compact-history {
  color: #94a3b8;
  font-size: 11px;
  cursor: pointer;
}
.migration-record {
  padding: 10px 0;
  border-top: 0.5px solid var(--color-border-tertiary, #e5e7eb);
}
.migration-record-head {
  display: flex;
  align-items: center;
  gap: 8px;
  font-size: 12px;
  color: #64748b;
}
.migration-record-schema {
  margin-left: auto;
  color: #94a3b8;
}
.migration-record-error {
  margin-top: 6px;
  color: #b91c1c;
  font-size: 12px;
}
.migration-record-list {
  margin: 8px 0 0;
  padding-left: 18px;
  font-size: 12px;
  color: #334155;
  line-height: 1.7;
}
.migration-record-backup {
  margin: 8px 0 0;
  padding: 8px;
  background: #f8fafc;
  border-radius: 6px;
  font-size: 11px;
  color: #475569;
  white-space: pre-wrap;
  max-height: 240px;
  overflow: auto;
}
.target-compact-na {
  color: #cbd5e1;
  font-size: 11px;
}
@media (max-width: 900px) {
  .target-compact-head,
  .target-compact-row {
    grid-template-columns: minmax(0, 1fr) 102px 72px 136px;
  }
  .target-compact-head span:nth-child(3),
  .target-compact-head span:nth-child(4),
  .target-compact-endpoint,
  .target-compact-structure {
    display: none;
  }
}
@media (max-width: 620px) {
  .target-compact-head {
    display: none;
  }
  .target-compact-row {
    grid-template-columns: minmax(0, 1fr) auto;
    gap: 4px 8px;
    padding: 9px 10px;
  }
  .target-compact-type {
    grid-column: 1;
    grid-row: 2;
  }
  .target-compact-row > .ant-tag {
    grid-column: 2;
    grid-row: 1;
    justify-self: end;
  }
  .target-compact-row :deep(.v2-target-actions) {
    grid-column: 1 / -1;
    grid-row: 3;
    justify-content: flex-end;
    margin-top: 2px;
  }
}
.v2-page-head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 12px;
  flex-wrap: wrap;
}
.v2-page-head h2 {
  margin: 0;
  font-size: 20px;
  color: #111827;
}
.v2-page-head p {
  margin: 6px 0 0;
  color: #64748b;
  font-size: 13px;
}
.v2-alert {
  margin: 0;
}
.v2-target-groups {
  display: flex;
  flex-direction: column;
  gap: 16px;
}
.v2-group-head {
  display: flex;
  align-items: baseline;
  gap: 8px;
  margin-bottom: 8px;
}
.v2-group-head h3 {
  margin: 0;
  font-size: 13px;
  color: #334155;
}
.v2-group-head span {
  color: #94a3b8;
  font-size: 12px;
}
.v2-target-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(300px, 1fr));
  gap: 10px;
}
.v2-target-card {
  display: flex;
  flex-direction: column;
  gap: 7px;
  padding: 12px;
  background: #fff;
  border: 1px solid #e2e8f0;
  border-radius: 12px;
}
.v2-target-card:hover {
  border-color: #c7d2fe;
}
.v2-target-card-top {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 8px;
}
.v2-target-title {
  display: flex;
  flex-direction: column;
  gap: 2px;
  min-width: 0;
}
.v2-target-title strong {
  font-size: 13px;
  color: #111827;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.v2-target-title span {
  color: #94a3b8;
  font-size: 11px;
}
.v2-target-facts {
  display: flex;
  flex-direction: column;
  gap: 2px;
  color: #64748b;
  font-size: 12px;
}
.v2-target-facts span {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.v2-target-tags {
  display: flex;
  flex-wrap: wrap;
  gap: 4px;
}

</style>

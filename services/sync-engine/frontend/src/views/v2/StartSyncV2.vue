<template>
  <section class="sync-v2-page">
    <header class="v2-page-head">
      <div>
        <h2>数据同步</h2>
        <p>选择发布或同步方式。</p>
      </div>
      <div class="v2-page-actions">
        <a-button
          v-if="targets.length"
          size="small"
          @click="targetsExpanded = !targetsExpanded"
        >
          <SettingOutlined />
          {{ targetsExpanded ? '收起目标' : '管理目标' }}
        </a-button>
        <a-button size="small" :disabled="binding" :loading="loading" @click="load">刷新</a-button>
      </div>
    </header>

    <a-alert
      v-if="error"
      type="error"
      show-icon
      :message="error"
      class="v2-alert"
    >
      <template #action>
        <a-button type="link" size="small" @click="load">重试</a-button>
      </template>
    </a-alert>

    <div v-if="targets.length" class="v2-overview-meta">
      <span>
        目标系统 <strong>{{ targets.length }}</strong>
        <em>数据 {{ dataTargets.length }} · 问数 {{ semanticTargets.length }}</em>
      </span>
      <span>
        问数语义 <strong>{{ domainStateLabel }}</strong>
        <em>{{ domainStateHint }}</em>
      </span>
      <a-button
        v-if="!semanticTargets.length || !domainStatus?.enabled"
        type="link"
        size="small"
        class="v2-inline-link"
        @click="goSemanticConfig"
      >去配置 →</a-button>
    </div>

    <template v-if="!loading || targets.length">
      <section class="v2-task-grid">
        <article class="v2-task-card v2-task-card--data">
          <div class="v2-task-head">
            <span class="v2-task-icon">⇵</span>
            <div>
              <h3>数据发布</h3>
              <span v-if="!dataChoices.length" class="v2-task-state">暂无可用目标</span>
            </div>
          </div>
          <p class="v2-task-desc">把本体对象和关系数据写入数据库目标，或写入 ONN / M3 图谱目标。</p>
          <div v-if="dataChoices.length" class="v2-platform-target">
            <strong>同步目标</strong>
            <a-select v-if="dataChoices.length > 1" v-model:value="choice" aria-label="同步目标"
              :options="dataChoices" :disabled="binding || loading" placeholder="请选择本次同步目标" />
            <span v-else>{{ dataChoices[0].label }}</span>
          </div>
          <p v-if="platformError" class="v2-task-warn">{{ platformError }}</p>
          <p v-if="selectedChoice?.candidate || (platformItems.length && !canManage && !dataTargets.length)" class="v2-task-desc">
            {{ selectedChoice?.target || canManage ? '直接使用 OntoPlato 当前域的连接配置，无需填写账号密码。' : '请联系项目管理员绑定此平台目标。' }}
          </p>
          <p v-else-if="!dataChoices.length && !platformError" class="v2-task-desc">请先在平台配置数据源，或联系管理员添加同步目标。</p>
          <p v-if="dataBlocked && (!selectedChoice?.candidate || selectedChoice?.target)" class="v2-task-blocked">
            {{ dataBlockedReason }} <a-button type="link" size="small" @click="handleBlockedTargets">去处理</a-button>
          </p>
          <p v-else-if="blockedDataTargets.length && !selectedChoice?.candidate" class="v2-task-warn">
            {{ blockedDataTargets.length }} 个目标暂不可发布，可先发布到其余目标
          </p>
          <div class="v2-task-footer">
            <a-button
              type="primary"
              :loading="binding"
              :disabled="!canStartData"
              @click="startData"
            >开始数据发布</a-button>
          </div>
        </article>

        <article class="v2-task-card v2-task-card--semantic">
          <div class="v2-task-head">
            <span class="v2-task-icon">◈</span>
            <div>
              <h3>问数语义发布</h3>
              <span v-if="!semanticTargets.length" class="v2-task-state">待添加问数目标</span>
            </div>
          </div>
          <p class="v2-task-desc">把 ontomap、业务术语、业务知识推送到问数系统（SmartQA）。</p>
          <div class="v2-task-footer">
            <a-button
              :type="semanticTargets.length ? 'default' : 'primary'"
              @click="semanticTargets.length ? startFlow('semantic') : openTargetAdd('smart_qa')"
            >{{ semanticTargets.length ? '开始语义发布' : '添加问数目标' }}</a-button>
          </div>
        </article>
      </section>

    </template>

    <section class="overview-targets" v-show="targets.length && targetsExpanded">
      <header class="hub-section-head">
        <div>
          <h3>目标系统</h3>
          <span>数据发布、问数语义和 API 源派发都依赖它。</span>
        </div>
        <a-button type="primary" size="small" @click="openTargetAdd()">添加目标</a-button>
      </header>
      <TargetsV2 :key="targetRevision" ref="targetsManager" embedded @changed="load" />
    </section>
  </section>
</template>

<script setup>
import { computed, h, nextTick, onMounted, onBeforeUnmount, ref, watch } from 'vue'
import { Modal } from 'ant-design-vue'
import { useRoute, useRouter } from 'vue-router'
import { SettingOutlined } from '@ant-design/icons-vue'
import { useProjectStore } from '@/stores/project'
import api from '@/api'
import {
  isDataTarget,
  isSemanticTarget,
  unwrap,
} from './v2Utils.js'
import TargetsV2 from './TargetsV2.vue'

const route = useRoute()
const router = useRouter()
const projectStore = useProjectStore()
const projectId = computed(() => Number(projectStore.currentProjectId || 0) || null)

const loading = ref(false)
const error = ref('')
const targets = ref([])
const domainStatus = ref(null)
const platformItems = ref([])
const platformError = ref('')
const canManage = ref(false)
const binding = ref(false)
const targetRevision = ref(0)
const choice = ref(undefined)
let disposed = false
onBeforeUnmount(() => { disposed = true })
const targetsManager = ref(null)
// 目标列表是索引维护等入口的所在地，默认展开，避免用户找不到。
const targetsExpanded = ref(true)

const dataTargets = computed(() => targets.value.filter(isDataTarget))
const semanticTargets = computed(() => targets.value.filter(item => isSemanticTarget(item)))

// 结构预检：只拦「所有数据库目标都不可用」这一种情况；部分可用时照常发布，
// 目标选择页会把需升级的目标标出来，不能让一个坏目标连坐其他目标。
const structureById = ref({})
const blockedStatuses = new Set(['upgrade_required', 'manual_review', 'unreachable'])
const blockedDataTargets = computed(() => dataTargets.value.filter(
  item => blockedStatuses.has(structureById.value[item.id]?.status)
))
const dataBlocked = computed(() => Boolean(dataTargets.value.length)
  && blockedDataTargets.value.length === dataTargets.value.length)
const dataBlockedReason = computed(() => {
  const statuses = blockedDataTargets.value.map(item => structureById.value[item.id]?.status)
  if (statuses.length && statuses.every(status => status === 'unreachable')) {
    return '所有数据目标都连不上，先检查目标配置'
  }
  if (statuses.every(status => status === 'upgrade_required')) return '所有数据目标都需要先升级结构'
  return '所有数据目标暂不可发布，请查看具体原因'
})

const dataChoices = computed(() => {
  const existing = dataTargets.value
  const choices = platformItems.value.map(candidate => {
    const target = existing.find(item => item.config?.platform_candidate_key === candidate.candidate_key
      && item.last_test_status === 'success')
    return {
      value: candidate.candidate_key, candidate, target,
      disabled: target ? blockedDataTargets.value.includes(target) : !canManage.value,
      label: ['平台 · ' + candidate.label, candidate.target_type, candidate.database].join(' / '),
    }
  })
  for (const target of existing) {
    if (choices.some(item => item.target === target)) continue
    const disabled = blockedDataTargets.value.includes(target) || target.last_test_status === 'failed'
    choices.push({
      value: 'saved:' + target.id, target, disabled,
      label: '已配置 · ' + (target.name || target.target_key) + (disabled ? '（不可用）' : ''),
    })
  }
  return choices
})
const selectedChoice = computed(() => dataChoices.value.find(item => item.value === choice.value))
const canStartData = computed(() => {
  const current = selectedChoice.value
  return !binding.value && !loading.value && !!current && !current.disabled
})

async function startData() {
  if (!canStartData.value) return
  const { target, candidate } = selectedChoice.value
  if (target) return startFlow('data', target.id)
  const project = projectId.value
  error.value = ''
  binding.value = true
  try {
    const receipt = unwrap(await api.application.ensurePlatformTarget(project, candidate.candidate_key))
    if (disposed || receipt?.cancelled || projectId.value !== project) return
    if (receipt?.candidate_key !== candidate.candidate_key || receipt.last_test_status !== 'success'
        || !Number.isSafeInteger(receipt.id) || receipt.id <= 0) throw Error('未能核验目标连接，请刷新后重试')
    await load()
    if (disposed || projectId.value !== project) return
    targetRevision.value++
    const bound = dataTargets.value.find(row => row.id === receipt.id)
    if (error.value || bound?.config?.platform_candidate_key !== candidate.candidate_key || bound.last_test_status !== 'success') {
      throw Error('未回读到已绑定的同步目标，请刷新后核对')
    }
    if (blockedDataTargets.value.some(row => row.id === receipt.id)) {
      throw Error('所选目标未通过结构检查，请在目标系统中查看详情')
    }
    await startFlow('data', receipt.id)
  } catch (err) {
    error.value = err?.message || '无法使用平台目标，请刷新后重试'
  } finally {
    binding.value = false
  }
}

async function loadStructures() {
  const rows = dataTargets.value.filter(item => ['postgresql', 'mysql', 'dm'].includes(
    String(item.target_type || '').toLowerCase()))
  await Promise.all(rows.map(async (target) => {
    try {
      const report = unwrap(await api.application.targetStructurePreflight(projectId.value, target.id))
      structureById.value = { ...structureById.value, [target.id]: report || null }
    } catch {
      // 预检失败不阻断发布：真正的判定在同步时的预检里。
    }
  }))
}

async function handleBlockedTargets() {
  targetsExpanded.value = true
  await nextTick()
  const blocked = blockedDataTargets.value
  const openIssue = (target) => targetsManager.value?.handleStructureIssue(target, structureById.value[target.id])
  if (blocked.length === 1) {
    openIssue(blocked[0])
    return
  }
  if (!blocked.length) return
  const dialog = Modal.info({
    title: '选择要处理的数据目标',
    content: () => h('ul', blocked.map(target => h('li', { key: target.id }, [
      h('button', {
        type: 'button',
        onClick: () => {
          dialog.destroy()
          openIssue(target)
        },
      }, target.name || target.target_key || `目标 #${target.id}`),
      ` ${structureById.value[target.id]?.hint || ''}`,
    ]))),
  })
}
const domainStateLabel = computed(() => {
  if (!semanticTargets.value.length) return '未配置'
  if (!domainStatus.value) return '未知'
  if (!domainStatus.value.enabled) return '未启用'
  const binding = domainStatus.value.binding
  return binding ? '已绑定' : '待创建'
})
const domainStateHint = computed(() => {
  if (!semanticTargets.value.length) return '问数语义发布不可用；数据发布不受影响'
  if (!domainStatus.value) return '未读取到业务域状态'
  if (!domainStatus.value.enabled) return '已添加问数目标，但默认业务域未启用'
  const binding = domainStatus.value.binding
  return binding ? String(binding.domain_name || binding.domain_id || '-') : '首次同步时自动创建'
})

function openTargetAdd(type = '') {
  targetsManager.value?.openAdd(type)
}

function goSemanticConfig() {
  openTargetAdd('smart_qa')
}

function startFlow(mode, targetId) {
  const path = mode === 'semantic' ? '/start/semantic' : '/start/data'
  const candidates = mode === 'semantic' ? semanticTargets.value : dataTargets.value
  const preferred = targetId ? candidates.find(item => item.id === targetId) : candidates.find(item => item.is_primary) || candidates[0]
  if (!preferred) return
  return router.push({
    path,
    query: { ...route.query, ...(preferred?.id ? { target: String(preferred.id) } : {}) },
  }).catch(() => { error.value = '无法进入发布向导，请刷新后重试' })
}

async function load() {
  if (!projectId.value) return
  loading.value = true
  error.value = ''
  try {
    const project = projectId.value
    platformError.value = ''
    const [targetRows, domain, platform] = await Promise.all([
      api.application.getTargets(project),
      api.application.getSmartqaDomainStatus(project).catch(() => null),
      api.application.getPlatformTargets(project).then(unwrap).catch(() => {
        platformError.value = '平台目标读取失败，请刷新重试。已配置的目标仍可使用。'
        return null
      }),
    ])
    if (disposed || project !== projectId.value) return
    const targetPayload = unwrap(targetRows)
    targets.value = Array.isArray(targetPayload?.items) ? targetPayload.items : (Array.isArray(targetPayload) ? targetPayload : [])
    platformItems.value = Array.isArray(platform?.items) ? platform.items : []
    if (platform?.protectedCount) platformError.value = '部分连接由平台加密管理，当前同步服务不能直接绑定，请使用已配置的目标。'
    canManage.value = platform?.canManage === true
    domainStatus.value = unwrap(domain) || null
    structureById.value = {}
    await loadStructures()
    if (!selectedChoice.value || selectedChoice.value.disabled) {
      const available = dataChoices.value.filter(item => !item.disabled)
      const uniquePlatform = platformItems.value.length === 1 && canManage.value
      if (dataChoices.value.length === 1) choice.value = dataChoices.value[0].value
      else if (uniquePlatform) choice.value = available.find(item => item.candidate)?.value
      else if (platformItems.value.length > 1 && canManage.value) choice.value = undefined
      else choice.value = available.find(item => item.target?.is_primary)?.value || (available.length === 1 ? available[0].value : undefined)
    }
  } catch (err) {
    choice.value = undefined
    targets.value = []
    platformItems.value = []
    error.value = err?.message || '数据同步概览加载失败'
  } finally {
    loading.value = false
  }
}

onMounted(async () => {
  await load()
  await applyManageTargets()
})

// 从向导等入口跳过来时带 manage_targets=1：目标系统没有独立页面，直接展开内嵌区块。
watch(() => route.query.manage_targets, applyManageTargets)

async function applyManageTargets() {
  if (!route.query.manage_targets) return
  targetsExpanded.value = true
  await nextTick()
  document.querySelector('.overview-targets')?.scrollIntoView({ block: 'start', behavior: 'smooth' })
}
</script>

<style scoped>
.sync-v2-page {
  display: flex;
  flex-direction: column;
  gap: 14px;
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
  margin: 5px 0 0;
  color: #64748b;
  font-size: 12px;
}
.v2-alert {
  margin: 0;
}
.v2-platform-target {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
  font-size: 13px;
  color: #334155;
}
.v2-platform-target .ant-select {
  flex: 1 1 220px;
  min-width: 0;
  max-width: 100%;
}
.v2-platform-target span {
  overflow-wrap: anywhere;
}
.v2-page-actions {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}
.v2-overview-meta {
  display: flex;
  align-items: baseline;
  gap: 5px 16px;
  flex-wrap: wrap;
  min-width: 0;
  padding: 0 2px;
  color: #64748b;
  font-size: 11.5px;
}
.v2-overview-meta > span {
  display: inline-flex;
  align-items: baseline;
  gap: 5px;
  min-width: 0;
}
.v2-overview-meta strong {
  color: #334155;
  font-size: 12px;
  font-weight: 600;
}
.v2-overview-meta em {
  color: #94a3b8;
  font-size: 11px;
  font-style: normal;
  overflow-wrap: anywhere;
}
.v2-inline-link {
  height: auto;
  padding: 0;
  font-size: inherit;
}
.hub-targets {
  display: flex;
  flex-direction: column;
  gap: 8px;
}
.overview-targets {
  margin-top: 2px;
  padding-top: 14px;
  border-top: 1px solid #e8ecf3;
}
.hub-section-head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 10px;
  flex-wrap: wrap;
}
.hub-section-head > div {
  display: flex;
  flex-direction: column;
  gap: 3px;
  min-width: 0;
}
.hub-section-head h3 {
  margin: 0;
  color: #111827;
  font-size: 14px;
}
.hub-section-head span {
  color: #64748b;
  font-size: 11px;
  line-height: 1.5;
}
.hub-target-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(210px, 1fr));
  gap: 8px;
}
.hub-target-group {
  min-width: 0;
  padding: 9px 11px;
  border: 1px solid #e8ecf3;
  border-radius: 10px;
  background: #fff;
}
.hub-target-group-head {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 8px;
  padding-bottom: 5px;
}
.hub-target-group-head strong {
  color: #334155;
  font-size: 11.5px;
}
.hub-target-group-head span {
  color: #94a3b8;
  font-size: 10.5px;
}
.hub-target-list {
  display: flex;
  flex-direction: column;
}
.hub-target-row {
  display: flex;
  align-items: baseline;
  flex-wrap: wrap;
  gap: 4px 6px;
  width: 100%;
  padding: 5px 0;
  border: 0;
  border-top: 1px solid #f8fafc;
  background: transparent;
  text-align: left;
  cursor: pointer;
}
.hub-target-row:hover strong {
  color: #4338ca;
}
.hub-target-dot {
  width: 6px;
  height: 6px;
  flex: 0 0 auto;
  border-radius: 50%;
  background: #cbd5e1;
}
.hub-target-dot.is-ok {
  background: #22c55e;
}
.hub-target-row strong {
  min-width: 0;
  overflow: hidden;
  color: #334155;
  font-size: 11px;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.hub-target-row em {
  color: #94a3b8;
  font-size: 10px;
  font-style: normal;
}
.hub-target-endpoint {
  flex: 1 1 100%;
  color: #94a3b8;
  font-size: 10px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.hub-target-empty {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  padding: 6px 0 2px;
  color: #94a3b8;
  font-size: 10.5px;
}
.hub-target-empty a {
  color: #4338ca;
  font-size: 10.5px;
}
.v2-task-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 14px;
}
.v2-task-card {
  display: flex;
  flex-direction: column;
  gap: 12px;
  padding: 16px 18px;
  background: #fff;
  border: 1px solid #e8ecf3;
  border-radius: 16px;
  transition: border-color 0.16s ease, box-shadow 0.16s ease;
}
.v2-task-card:hover {
  border-color: #c7d2fe;
  box-shadow: 0 6px 20px rgba(79, 70, 229, 0.08);
}
.v2-task-head {
  display: flex;
  align-items: center;
  gap: 9px;
}
.v2-task-head > div {
  display: flex;
  flex-direction: column;
  gap: 2px;
  min-width: 0;
}
.v2-task-state {
  color: #b45309;
  font-size: 10.5px;
  line-height: 1.4;
}
.v2-task-desc {
  margin: 0;
  color: #64748b;
  font-size: 12.5px;
  line-height: 1.65;
}
.v2-task-blocked,
.v2-task-warn {
  margin: 6px 0 0;
  font-size: 11.5px;
  line-height: 1.5;
}
.v2-task-blocked {
  color: #b45309;
}
.v2-task-blocked a {
  color: #b45309;
  text-decoration: underline;
}
.v2-task-warn {
  color: #94a3b8;
}
.v2-task-icon {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 30px;
  height: 30px;
  flex: 0 0 auto;
  border-radius: 9px;
  background: #eef2ff;
  color: #4338ca;
  font-size: 16px;
}
.v2-task-card--semantic .v2-task-icon {
  background: #eff6ff;
  color: #2563eb;
}
.v2-task-head h3 {
  margin: 0;
  font-size: 16px;
  color: #111827;
}
.v2-task-footer {
  margin-top: auto;
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
}
@media (max-width: 980px) {
  .v2-task-grid {
    grid-template-columns: 1fr;
  }
}
@media (max-width: 560px) {
  .v2-overview-meta > span {
    width: 100%;
  }
}
</style>

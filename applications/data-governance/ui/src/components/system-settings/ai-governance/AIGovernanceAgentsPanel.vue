<script setup lang="ts">
/**
 * AI 治理中心「Agent」分区（用户自定义 Agent，MVP）。
 *
 * 方案：docs/ai-harness-redesign/2026-11-02-通用Agent平台改造与评测方案.md §5
 * 契约：与 WS-D1（agent-backend）对齐 —— `GET/POST/PUT/DELETE /api/v1/ai/agents`、`/{id}/publish`、`/{id}/versions`。
 *
 * 口径：
 * - 内置 Agent 只读（`is_builtin=true`，主键 `builtin:*`），后端写入一律 403，这里只给「查看」；
 * - 「我的 / 项目 / 内置」筛选 = 可见范围 + 归属，纯前端按列表字段切分（不额外打接口）；
 * - `skill_keys` / `tool_keys` 为 `null` = 全量（运行时按用户权限与项目边界收敛），`[]` = 不给；
 * - 「用此 Agent 新开会话」调用既有 `POST /api/v1/ai/conversations` 带 `agent_key`，
 *   成功后跳到工作台并打开该会话；失败**不伪造成功**，直接把后端错误抛给用户。
 */
import { computed, onMounted, reactive, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { message, Modal } from 'ant-design-vue'
import api from '@/api'
import { useUserStore } from '@/stores/user'
import { useAiRuntimeStore } from '@/stores/ai-runtime'
import { formatAppDateTime } from '@/utils/time.js'
import { t } from '@/i18n'
import WorkbenchSegmentedTabs from '@/views/project-workbench/components/WorkbenchSegmentedTabs.vue'

interface AgentRow {
  /** 内置线来自代码清单时可能没有 DB 行（id=null）。 */
  id?: number | null
  agent_key: string
  name: string
  icon?: string
  summary?: string
  persona?: string
  instructions?: string
  domain_pack_key?: string | null
  skill_keys?: string[] | null
  tool_keys?: string[] | null
  model_profile?: string
  max_steps?: number
  visibility?: string
  status?: string
  is_builtin?: boolean
  can_edit?: boolean
  owner_user_id?: number | null
  project_id?: number | null
  published_version_id?: number | null
  created_at?: string
  updated_at?: string
  /** 前端聚合用：来自哪个 scope（builtin/mine/project），后端未返回 is_builtin 时兜底判据。 */
  _scope?: string
}

const route = useRoute()
const router = useRouter()
const userStore = useUserStore()
const aiRuntimeStore = useAiRuntimeStore()
const emit = defineEmits<{ (event: 'count-change', count: number): void }>()

const projectId = computed(() => Number(route.params.projectId || 0))
const currentUserId = computed(() => Number(userStore.userInfo?.id || 0))

const loading = ref(false)
const errorMessage = ref('')
const agents = ref<AgentRow[]>([])

// ---------------- 筛选（全部 / 内置 / 我的 / 项目） ----------------
const activeFilter = ref<'all' | 'builtin' | 'mine' | 'project'>('all')
const page = ref(1)
const pageSize = ref(10)

function isBuiltin(agent: AgentRow) {
  return agent.is_builtin === true || agent._scope === 'builtin'
}

/** 「我的」= 非内置 + 我创建的（`owner_user_id` 对得上；老接口没给 owner 时退回私有可见范围）。 */
function isMine(agent: AgentRow) {
  if (isBuiltin(agent)) return false
  if (agent._scope === 'mine') return true
  const ownerId = Number(agent.owner_user_id || 0)
  if (ownerId && currentUserId.value) return ownerId === currentUserId.value
  return String(agent.visibility || 'private') === 'private'
}

/** 「项目」= 非内置 + 项目可见范围（需在项目上下文里才有意义）。 */
function isProjectScoped(agent: AgentRow) {
  if (isBuiltin(agent)) return false
  return String(agent.visibility || '') === 'project'
}

const filterCounts = computed(() => ({
  all: agents.value.length,
  builtin: agents.value.filter(isBuiltin).length,
  mine: agents.value.filter(isMine).length,
  project: agents.value.filter(isProjectScoped).length,
}))

const filterOptions = computed(() => [
  { key: 'all', label: t('全部'), count: filterCounts.value.all },
  { key: 'builtin', label: t('内置'), count: filterCounts.value.builtin },
  { key: 'mine', label: t('我的'), count: filterCounts.value.mine },
  { key: 'project', label: t('项目'), count: filterCounts.value.project },
])

const filteredAgents = computed(() => {
  const list = agents.value.filter((agent) => {
    if (activeFilter.value === 'builtin') return isBuiltin(agent)
    if (activeFilter.value === 'mine') return isMine(agent)
    if (activeFilter.value === 'project') return isProjectScoped(agent)
    return true
  })
  return [...list].sort((a, b) => {
    // 内置线在前（只读参考），其余按更新时间倒序。
    const builtinDiff = Number(isBuiltin(b)) - Number(isBuiltin(a))
    if (builtinDiff) return builtinDiff
    return String(b.updated_at || '').localeCompare(String(a.updated_at || ''))
  })
})

const pagedAgents = computed(() => {
  const start = (page.value - 1) * pageSize.value
  return filteredAgents.value.slice(start, start + pageSize.value)
})
watch([activeFilter, pageSize, agents], () => { page.value = 1 })
watch(() => filteredAgents.value.length, (total) => {
  const maxPage = Math.max(1, Math.ceil(total / pageSize.value))
  if (page.value > maxPage) page.value = maxPage
  emit('count-change', agents.value.length)
}, { immediate: true })

// ---------------- 展示文案 ----------------
const visibilityLabel = (value?: string) => {
  const key = String(value || 'private')
  if (key === 'project') return t('项目共享')
  if (key === 'builtin') return t('内置')
  return t('私有')
}
const statusLabel = (value?: string) => {
  const key = String(value || 'draft')
  if (key === 'published') return t('已发布')
  if (key === 'draft') return t('草稿')
  if (key === 'archived') return t('已归档')
  return key
}
const statusTone = (value?: string) => {
  const key = String(value || 'draft')
  if (key === 'published') return 'is-ok'
  if (key === 'draft') return 'is-draft'
  return 'is-muted'
}
/** 模型档：后端目前只透传字符串（default/reasoning/light），这里做可读映射。 */
const modelProfileLabel = (value?: string) => {
  const key = String(value || 'default')
  if (key === 'reasoning') return t('推理模型')
  if (key === 'light') return t('轻量模型')
  if (key === 'default') return t('平台默认')
  return key
}
const modelProfileOptions = [
  { value: 'default', label: t('平台默认') },
  { value: 'reasoning', label: t('推理模型') },
  { value: 'light', label: t('轻量模型') },
]

// ---------------- 列表加载 ----------------
function errorText(error: any): string {
  return String(
    error?.response?.data?.message
    || error?.message
    || t('请求失败'),
  )
}

function unwrapItems(payload: any): AgentRow[] {
  if (!payload) return []
  if (Array.isArray(payload)) return payload
  if (Array.isArray(payload.items)) return payload.items
  if (Array.isArray(payload.data?.items)) return payload.data.items
  if (Array.isArray(payload.agents)) return payload.agents
  return []
}

async function loadAgents() {
  loading.value = true
  errorMessage.value = ''
  try {
    // 后端 `scope=all` = 内置线 + 我的 + 当前项目共享（给了 project_id 时），一次取全再按可见范围切 TAB。
    const payload: any = await api.aiAgents.list({
      scope: 'all',
      ...(projectId.value ? { project_id: projectId.value } : {}),
    })
    agents.value = unwrapItems(payload)
  } catch (error: any) {
    agents.value = []
    // 接口未就绪（WS-D1 未合并/未重建镜像）时走这里：明确报错，不显示"暂无数据"掩盖问题。
    errorMessage.value = `${errorText(error)}（Agent 接口可能尚未就绪）`
  } finally {
    loading.value = false
  }
}

// ---------------- 技能 / 工具 / 领域包候选 ----------------
const skillOptions = ref<Array<{ label: string; value: string }>>([])
const toolGroups = ref<Array<{ label: string; options: Array<{ label: string; value: string }> }>>([])
const domainPacksFromApi = ref<Array<{ label: string; value: string }>>([])
const catalogLoading = ref(false)

/** 能力域文案与 AIGovernanceToolsPanel 保持一致（该面板未导出常量，这里只保留用得到的中文名）。 */
const capabilityDomainLabel: Record<string, string> = {
  business_commit: t('业务提交'),
  db_read: t('数据库读取'),
  db_write: t('数据库写入'),
  ontology_write: t('本体写入'),
  ontology_read: t('本体读取'),
  ontology_validate: t('本体校验'),
  ontology_report: t('本体报告'),
  ontology_mapping: t('本体映射'),
  ontology_audit: t('本体审计'),
  ontology_snapshot: t('本体快照'),
  ontology_quality: t('本体质量'),
  validation: t('校验'),
  search: t('搜索'),
  interaction: t('交互'),
  context: t('上下文'),
  runtime: t('运行时'),
  model_task: t('模型任务'),
  agent_ops: t('Agent 操作'),
  artifact: t('产物管理'),
  ui_navigation: t('界面导航'),
  ui_refresh: t('界面刷新'),
}

const domainPackOptions = computed(() => {
  const seen = new Map<string, string>()
  for (const item of domainPacksFromApi.value) seen.set(item.value, item.label)
  // 已存 Agent 里出现过但接口没枚举到的领域包也保留可选项，避免编辑后值丢失。
  for (const agent of agents.value) {
    const key = String(agent.domain_pack_key || '').trim()
    if (key && !seen.has(key)) seen.set(key, key)
  }
  return Array.from(seen.entries()).map(([value, label]) => ({ value, label }))
})

async function loadCatalogs() {
  catalogLoading.value = true
  const [skillResult, toolResult, promptResult] = await Promise.allSettled([
    api.skills.list(),
    api.toolManagement.list(),
    api.promptAssets.list(),
  ])

  if (skillResult.status === 'fulfilled') {
    const payload: any = skillResult.value || {}
    const list: any[] = payload.skills || payload.data?.skills || []
    skillOptions.value = list
      .map((item) => ({
        value: String(item.skill_id || item.key || ''),
        label: String(item.display_name || item.name || item.skill_id || ''),
      }))
      .filter((item) => item.value)
  }

  if (toolResult.status === 'fulfilled') {
    const payload: any = toolResult.value || {}
    const list: any[] = payload.tools || payload.data?.tools || []
    const grouped = new Map<string, Array<{ label: string; value: string }>>()
    for (const item of list) {
      const key = String(item.tool_key || '')
      if (!key) continue
      const domain = String(item.capability_domain || 'runtime')
      if (!grouped.has(domain)) grouped.set(domain, [])
      grouped.get(domain)!.push({ value: key, label: String(item.name || key) })
    }
    toolGroups.value = Array.from(grouped.entries())
      .sort((a, b) => (capabilityDomainLabel[a[0]] || a[0]).localeCompare(capabilityDomainLabel[b[0]] || b[0], 'zh-Hans-CN'))
      .map(([domain, options]) => ({
        label: capabilityDomainLabel[domain] || domain,
        options: options.sort((a, b) => a.label.localeCompare(b.label, 'zh-Hans-CN')),
      }))
  }

  if (promptResult.status === 'fulfilled') {
    const payload: any = promptResult.value || {}
    const assets: any[] = payload.assets || payload.data?.assets || []
    domainPacksFromApi.value = assets
      .filter((asset) => String(asset?.prompt_key || '').startsWith('ai_workbench_runtime.domain.'))
      .map((asset) => {
        const suffix = String(asset.prompt_key).slice('ai_workbench_runtime.domain.'.length)
        const rawName = String(asset.name || '')
        return {
          value: `domains/${suffix}`,
          label: rawName && rawName !== asset.prompt_key ? rawName : suffix,
        }
      })
  }
  catalogLoading.value = false
}

// ---------------- 新建 / 编辑 / 查看 ----------------
const drawerOpen = ref(false)
const drawerMode = ref<'create' | 'edit' | 'view'>('create')
const editingAgent = ref<AgentRow | null>(null)
const saving = ref(false)
const formRef = ref<any>(null)

const form = reactive({
  name: '',
  icon: '',
  summary: '',
  persona: '',
  instructions: '',
  domain_pack_key: '',
  skill_mode: 'all' as 'all' | 'custom',
  skill_keys: [] as string[],
  tool_mode: 'all' as 'all' | 'custom',
  tool_keys: [] as string[],
  model_profile: 'default',
  max_steps: 12,
  visibility: 'private',
})

const readonly = computed(() => drawerMode.value === 'view')
const drawerTitle = computed(() => {
  if (drawerMode.value === 'create') return t('新建 Agent')
  if (drawerMode.value === 'view') return editingAgent.value?.name || t('Agent 详情')
  return t('编辑 Agent')
})

function resetForm() {
  form.name = ''
  form.icon = ''
  form.summary = ''
  form.persona = ''
  form.instructions = ''
  form.domain_pack_key = ''
  form.skill_mode = 'all'
  form.skill_keys = []
  form.tool_mode = 'all'
  form.tool_keys = []
  form.model_profile = 'default'
  form.max_steps = 12
  form.visibility = 'private'
}

function fillForm(agent: AgentRow) {
  form.name = String(agent.name || '')
  form.icon = String(agent.icon || '')
  form.summary = String(agent.summary || '')
  form.persona = String(agent.persona || '')
  form.instructions = String(agent.instructions || '')
  form.domain_pack_key = String(agent.domain_pack_key || '')
  // null = 全量（显示为"全部"）；显式列表 = 白名单（含空列表 = 不给）。
  form.skill_mode = agent.skill_keys == null ? 'all' : 'custom'
  form.skill_keys = Array.isArray(agent.skill_keys) ? [...agent.skill_keys] : []
  form.tool_mode = agent.tool_keys == null ? 'all' : 'custom'
  form.tool_keys = Array.isArray(agent.tool_keys) ? [...agent.tool_keys] : []
  form.model_profile = String(agent.model_profile || 'default')
  form.max_steps = Number(agent.max_steps || 12) || 12
  form.visibility = String(agent.visibility || 'private')
}

function openCreate() {
  resetForm()
  editingAgent.value = null
  drawerMode.value = 'create'
  drawerOpen.value = true
}

async function openAgent(agent: AgentRow, mode: 'edit' | 'view' = 'edit') {
  editingAgent.value = agent
  drawerMode.value = agent.is_builtin || agent.can_edit === false ? 'view' : mode
  fillForm(agent)
  drawerOpen.value = true
  // 内置线来自代码清单时可能没有 DB 行（id 为空），列表字段已够展示，直接跳过详情请求。
  if (!agent.id) return
  // 列表字段可能被裁剪（如 instructions 只在详情里返回），打开时补一次详情。
  try {
    const detail = await api.aiAgents.get(agent.id)
    const payload: any = detail || {}
    const full: AgentRow = payload.data?.agent || payload.agent || payload
    if (full && (full.agent_key || full.id)) {
      const merged = { ...agent, ...full, is_builtin: full.is_builtin ?? agent.is_builtin, can_edit: full.can_edit ?? agent.can_edit }
      editingAgent.value = merged
      if (drawerMode.value !== 'create') fillForm(merged)
    }
  } catch {
    // 详情接口未就绪时退回列表字段，不阻塞查看/编辑。
  }
}

function buildPayload() {
  const skillKeys = form.skill_mode === 'all' ? null : [...form.skill_keys]
  const toolKeys = form.tool_mode === 'all' ? null : [...form.tool_keys]
  const payload: Record<string, any> = {
    name: form.name.trim(),
    icon: form.icon.trim(),
    summary: form.summary.trim(),
    persona: form.persona.trim(),
    instructions: form.instructions.trim(),
    domain_pack_key: form.domain_pack_key || null,
    skill_keys: skillKeys,
    tool_keys: toolKeys,
    model_profile: form.model_profile,
    max_steps: Number(form.max_steps) || 12,
    visibility: form.visibility,
  }
  if (form.visibility === 'project') payload.project_id = projectId.value || null
  return payload
}

async function validateForm() {
  try {
    await formRef.value?.validate?.()
    return true
  } catch {
    return false
  }
}

async function saveDraft() {
  if (readonly.value) return
  if (!(await validateForm())) return
  if (!form.name.trim()) {
    message.warning(t('请填写 Agent 名称'))
    return
  }
  if (form.visibility === 'project' && !projectId.value) {
    message.warning(t('项目共享需要项目上下文，请从项目内打开'))
    return
  }
  saving.value = true
  try {
    if (drawerMode.value === 'create') {
      const created: any = await api.aiAgents.create(buildPayload())
      const createdRow: AgentRow = created?.data?.agent || created?.agent || created
      message.success(t('Agent 已创建（草稿），发布后才能开新会话'))
      drawerOpen.value = false
      await loadAgents()
      // 新建后直接进入编辑态，方便继续配置或发布。
      if (createdRow?.id) {
        const match = agents.value.find((item) => item.id === createdRow.id)
        if (match) await openAgent(match, 'edit')
      }
    } else if (editingAgent.value) {
      await api.aiAgents.update(editingAgent.value.id, buildPayload())
      message.success(t('Agent 已保存'))
      drawerOpen.value = false
      await loadAgents()
    }
  } catch (error: any) {
    message.error(errorText(error))
  } finally {
    saving.value = false
  }
}

async function createAndPublish() {
  if (drawerMode.value !== 'create' || !(await validateForm())) return
  if (!form.name.trim()) {
    message.warning(t('请填写 Agent 名称'))
    return
  }
  saving.value = true
  try {
    const created: any = await api.aiAgents.create(buildPayload())
    const createdRow: AgentRow = created?.data?.agent || created?.agent || created
    if (!createdRow?.id) throw new Error(t('创建成功但未返回 Agent ID，请刷新列表'))
    await api.aiAgents.publish(createdRow.id, { change_summary: t('首次发布') })
    message.success(t('Agent 已创建并发布'))
    drawerOpen.value = false
    await loadAgents()
  } catch (error: any) {
    message.error(errorText(error))
  } finally {
    saving.value = false
  }
}

// ---------------- 发布 ----------------
const publishOpen = ref(false)
const publishTarget = ref<AgentRow | null>(null)
const publishSummary = ref('')
const publishing = ref(false)

function openPublish(agent: AgentRow) {
  publishTarget.value = agent
  publishSummary.value = ''
  publishOpen.value = true
}

async function confirmPublish() {
  if (!publishTarget.value?.id) return
  publishing.value = true
  try {
    await api.aiAgents.publish(publishTarget.value.id, { change_summary: publishSummary.value.trim() })
    message.success(t('Agent 已发布'))
    publishOpen.value = false
    await loadAgents()
  } catch (error: any) {
    message.error(errorText(error))
  } finally {
    publishing.value = false
  }
}

// ---------------- 版本记录 ----------------
const versionsOpen = ref(false)
const versionsLoading = ref(false)
const versionsAgent = ref<AgentRow | null>(null)
const versions = ref<any[]>([])

async function openVersions(agent: AgentRow) {
  if (!agent.id) return
  versionsAgent.value = agent
  versions.value = []
  versionsOpen.value = true
  versionsLoading.value = true
  try {
    const payload: any = await api.aiAgents.versions(agent.id)
    versions.value = payload?.items || payload?.data?.items || []
  } catch (error: any) {
    message.error(errorText(error))
  } finally {
    versionsLoading.value = false
  }
}

// ---------------- 删除 ----------------
function openDelete(agent: AgentRow) {
  if (!agent.id) return
  Modal.confirm({
    title: t('删除 Agent'),
    content: t('确定删除「{0}」吗？删除后不可恢复。', [agent.name || agent.agent_key]),
    okText: t('删除'),
    okType: 'danger',
    cancelText: t('取消'),
    onOk: async () => {
      try {
        await api.aiAgents.delete(agent.id)
        message.success(t('Agent 已删除'))
        await loadAgents()
      } catch (error: any) {
        message.error(errorText(error))
        throw error
      }
    },
  })
}

/** 「更多」下拉的分发（a-menu 的 click 事件带 { key }）。 */
function handleRowAction(info: any, agent: AgentRow) {
  const key = String(info?.key || '')
  if (key === 'publish') openPublish(agent)
  else if (key === 'versions') openVersions(agent)
  else if (key === 'delete') openDelete(agent)
}

// ---------------- 用此 Agent 新开会话 ----------------
const startingAgentKey = ref('')

function canStartSession(agent: AgentRow) {
  if (isBuiltin(agent)) return true
  return String(agent.status || 'draft') === 'published'
}

/**
 * 用该 Agent 新开一条 Harness 会话。
 *
 * 契约（WS-D1）：`POST /api/v1/ai/conversations` 接受 `agent_key`；未知/无权返回 400/403。
 * TODO(联调)：后端该字段合并前，这里会拿到后端真实错误（如「未知的专家」），
 * 前端不伪造成功、不创建空壳会话，只把结果如实报给用户。
 */
async function startSession(agent: AgentRow) {
  if (!canStartSession(agent)) {
    message.warning(t('该 Agent 还是草稿，请先发布后再开新会话'))
    return
  }
  if (!projectId.value) {
    message.warning(t('请先进入项目，再使用该 Agent 新开会话'))
    return
  }
  startingAgentKey.value = agent.agent_key
  try {
    // 会话创建统一走 runtime store（架构守卫测试要求；面板不直调 aiRuntime.createConversation）。
    const created: any = await aiRuntimeStore.createWorkbenchConversationForAgent({
      agentKey: agent.agent_key,
      projectId: projectId.value,
    })
    const conversationId = String(created?.conversation_id || '').trim()
    if (!conversationId) throw new Error(t('会话创建成功但未返回 conversation_id'))
    message.success(t('已用「{0}」新开会话', [agent.name || agent.agent_key]))
    await router.push({
      name: 'project-workbench',
      params: { projectId: projectId.value },
      query: { conversation_id: conversationId },
    })
  } catch (error: any) {
    // 后端 agent_key 契约未就绪时，错误文案会直接说明原因（例如「未知的专家」）。
    message.error(errorText(error))
  } finally {
    startingAgentKey.value = ''
  }
}

onMounted(() => {
  loadCatalogs()
  loadAgents()
})
</script>

<template>
  <div class="agents-panel">
    <div class="agents-tabs-wrap">
      <WorkbenchSegmentedTabs
        v-model="activeFilter"
        size="sm"
        :options="filterOptions"
        :aria-label="t('Agent 可见范围')"
      />
    </div>

    <div class="action-bar">
      <span class="section-title">{{ t('自定义 Agent') }}</span>
      <a-button
        type="primary"
        size="small"
        @click="openCreate"
      >
        {{ t('新建 Agent') }}
      </a-button>
    </div>

    <a-alert
      v-if="errorMessage"
      class="load-error"
      type="error"
      show-icon
      :message="errorMessage"
    >
      <template #action>
        <a-button
          size="small"
          @click="loadAgents"
        >
          {{ t('重试') }}
        </a-button>
      </template>
    </a-alert>

    <a-spin :spinning="loading">
      <a-empty
        v-if="!loading && !filteredAgents.length && !errorMessage"
        :description="activeFilter === 'project' && !projectId ? t('进入项目后可查看项目共享的 Agent') : t('暂无 Agent')"
      >
        <a-button
          v-if="activeFilter !== 'project'"
          type="primary"
          @click="openCreate"
        >
          {{ t('新建 Agent') }}
        </a-button>
      </a-empty>

      <div
        v-else-if="filteredAgents.length"
        class="table-wrap"
      >
        <table class="agent-table">
          <colgroup>
            <col style="width: 132px">
            <col style="width: auto">
            <col style="width: 64px">
            <col style="width: 58px">
            <col style="width: 68px">
            <col style="width: 84px">
            <col style="width: 122px">
          </colgroup>
          <thead>
            <tr>
              <th>{{ t('名称') }}</th>
              <th>{{ t('摘要') }}</th>
              <th>{{ t('可见范围') }}</th>
              <th>{{ t('状态') }}</th>
              <th>{{ t('模型档') }}</th>
              <th>{{ t('更新时间') }}</th>
              <th>{{ t('操作') }}</th>
            </tr>
          </thead>
          <tbody>
            <tr
              v-for="agent in pagedAgents"
              :key="agent.agent_key || agent.id"
            >
              <td class="col-name">
                <button
                  type="button"
                  class="name-btn"
                  :title="agent.agent_key"
                  @click="openAgent(agent, isBuiltin(agent) ? 'view' : 'edit')"
                >
                  <span class="agent-icon">{{ agent.icon || '🤖' }}</span>
                  <span class="agent-name">{{ agent.name || agent.agent_key }}</span>
                  <span
                    v-if="isBuiltin(agent)"
                    class="inline-tag"
                  >{{ t('内置') }}</span>
                </button>
              </td>
              <td
                class="col-summary"
                :title="agent.summary || ''"
              >
                {{ agent.summary || t('暂无摘要') }}
              </td>
              <td class="col-meta">
                <span class="pill">{{ visibilityLabel(agent.visibility) }}</span>
              </td>
              <td class="col-meta">
                <span
                  class="pill"
                  :class="statusTone(agent.status)"
                >{{ statusLabel(agent.status) }}</span>
              </td>
              <td class="col-meta col-model">
                {{ modelProfileLabel(agent.model_profile) }}
              </td>
              <td class="col-time">
                {{ agent.updated_at ? formatAppDateTime(agent.updated_at) : '-' }}
              </td>
              <td class="col-actions">
                <button
                  type="button"
                  class="row-link"
                  :disabled="!canStartSession(agent) || startingAgentKey === agent.agent_key"
                  :title="canStartSession(agent) ? t('用此 Agent 新开会话') : t('草稿发布后才能开新会话')"
                  @click="startSession(agent)"
                >
                  {{ startingAgentKey === agent.agent_key ? t('创建中…') : t('新会话') }}
                </button>
                <button
                  v-if="!isBuiltin(agent) && agent.can_edit !== false"
                  type="button"
                  class="row-link"
                  @click="openAgent(agent, 'edit')"
                >
                  {{ t('编辑') }}
                </button>
                <button
                  v-else
                  type="button"
                  class="row-link"
                  @click="openAgent(agent, 'view')"
                >
                  {{ t('查看') }}
                </button>
                <a-dropdown
                  v-if="!isBuiltin(agent) && agent.can_edit !== false"
                  trigger="click"
                >
                  <button
                    type="button"
                    class="row-link"
                  >
                    {{ t('更多') }}
                  </button>
                  <template #overlay>
                    <a-menu @click="(info: any) => handleRowAction(info, agent)">
                      <a-menu-item key="publish">
                        {{ t('发布') }}
                      </a-menu-item>
                      <a-menu-item key="versions">
                        {{ t('版本记录') }}
                      </a-menu-item>
                      <a-menu-divider />
                      <a-menu-item
                        key="delete"
                        danger
                      >
                        {{ t('删除') }}
                      </a-menu-item>
                    </a-menu>
                  </template>
                </a-dropdown>
              </td>
            </tr>
          </tbody>
        </table>

        <div class="pager">
          <a-pagination
            v-model:current="page"
            v-model:page-size="pageSize"
            :total="filteredAgents.length"
            size="small"
            :show-size-changer="true"
            :page-size-options="['10', '20', '50', '100']"
            :show-total="(total: number) => t('共 {0} 项', [total])"
          />
        </div>
      </div>
    </a-spin>

    <!-- 新建 / 编辑 / 查看抽屉 -->
    <a-drawer
      v-model:open="drawerOpen"
      :title="drawerTitle"
      :width="560"
      destroy-on-close
      :body-style="{ padding: '16px 20px 24px' }"
    >
      <div
        v-if="readonly && editingAgent?.is_builtin"
        class="readonly-banner"
      >
        {{ t('平台内置 Agent 只读：如需改动请先「复制为我的」（后续版本提供）。') }}
      </div>

      <a-form
        ref="formRef"
        layout="vertical"
        :disabled="readonly"
        :model="form"
        :rules="{ name: [{ required: true, message: t('请填写 Agent 名称'), trigger: 'blur' }] }"
      >
        <div class="form-row">
          <a-form-item
            :label="t('名称')"
            name="name"
            class="grow"
          >
            <a-input
              v-model:value="form.name"
              :maxlength="40"
              :placeholder="t('如：合同审查助手')"
            />
          </a-form-item>
          <a-form-item
            :label="t('图标')"
            class="icon-field"
          >
            <a-input
              v-model:value="form.icon"
              :maxlength="4"
              :placeholder="t('emoji')"
            />
          </a-form-item>
        </div>

        <a-form-item :label="t('摘要')">
          <a-textarea
            v-model:value="form.summary"
            :rows="2"
            :maxlength="200"
            :placeholder="t('一句话说明它能做什么、适合谁用')"
          />
        </a-form-item>

        <a-form-item :label="t('人设（persona）')">
          <a-textarea
            v-model:value="form.persona"
            :rows="3"
            :placeholder="t('它是谁、用什么口吻、遵循什么边界')"
          />
        </a-form-item>

        <a-form-item :label="t('指令（instructions）')">
          <a-textarea
            v-model:value="form.instructions"
            :rows="5"
            :placeholder="t('必须遵守的规则与工作方式；不要写长流程手册')"
          />
        </a-form-item>

        <a-form-item :label="t('领域包')">
          <a-select
            v-model:value="form.domain_pack_key"
            allow-clear
            :loading="catalogLoading"
            :options="domainPackOptions"
            :placeholder="t('不指定 = 按任务自动选择')"
          />
        </a-form-item>

        <a-form-item :label="t('技能')">
          <a-radio-group
            v-model:value="form.skill_mode"
            class="tool-mode"
          >
            <a-radio value="all">
              {{ t('全部技能') }}
            </a-radio>
            <a-radio value="custom">
              {{ t('仅指定技能') }}
            </a-radio>
          </a-radio-group>
          <div class="field-hint">
            {{ t('「全部技能」= 按任务与权限自动选择，不是提权。') }}
          </div>
          <a-select
            v-if="form.skill_mode === 'custom'"
            v-model:value="form.skill_keys"
            class="tool-select"
            mode="multiple"
            allow-clear
            :loading="catalogLoading"
            :options="skillOptions"
            :max-tag-count="3"
            :placeholder="t('选择该 Agent 可用的技能')"
          />
        </a-form-item>

        <a-form-item :label="t('工具')">
          <a-radio-group
            v-model:value="form.tool_mode"
            class="tool-mode"
          >
            <a-radio value="all">
              {{ t('全部工具') }}
            </a-radio>
            <a-radio value="custom">
              {{ t('仅指定工具') }}
            </a-radio>
          </a-radio-group>
          <div class="field-hint">
            {{ t('「全部工具」= 按你的权限与项目边界收敛，不是提权。') }}
          </div>
          <a-select
            v-if="form.tool_mode === 'custom'"
            v-model:value="form.tool_keys"
            class="tool-select"
            mode="multiple"
            allow-clear
            :loading="catalogLoading"
            :options="toolGroups"
            :max-tag-count="3"
            :placeholder="t('选择该 Agent 可用的工具（按用途分组）')"
          />
        </a-form-item>

        <div class="form-row">
          <a-form-item
            :label="t('模型档')"
            class="grow"
          >
            <a-select
              v-model:value="form.model_profile"
              :options="modelProfileOptions"
            />
          </a-form-item>
          <a-form-item :label="t('最大步数')">
            <a-input-number
              v-model:value="form.max_steps"
              :min="1"
              :max="64"
              style="width: 110px"
            />
          </a-form-item>
        </div>

        <a-form-item :label="t('可见范围')">
          <a-radio-group v-model:value="form.visibility">
            <a-radio value="private">
              {{ t('私有（仅自己）') }}
            </a-radio>
            <a-radio
              value="project"
              :disabled="!projectId"
            >
              {{ t('项目共享') }}
            </a-radio>
          </a-radio-group>
          <div
            v-if="!projectId"
            class="field-hint"
          >
            {{ t('项目共享需要项目上下文：请从项目内打开本页。') }}
          </div>
        </a-form-item>

        <div
          v-if="!readonly && editingAgent"
          class="drawer-meta"
        >
          <span>{{ t('状态：') }}{{ statusLabel(editingAgent.status) }}</span>
          <span class="meta-sep">·</span>
          <span>{{ t('标识：') }}{{ editingAgent.agent_key }}</span>
        </div>
      </a-form>

      <template #footer>
        <div class="drawer-footer">
          <a-button @click="drawerOpen = false">
            {{ readonly ? t('关闭') : t('取消') }}
          </a-button>
          <template v-if="!readonly">
            <a-button
              :loading="saving"
              @click="saveDraft"
            >
              {{ drawerMode === 'create' ? t('创建草稿') : t('保存') }}
            </a-button>
            <a-button
              v-if="drawerMode === 'create'"
              type="primary"
              :loading="saving"
              @click="createAndPublish"
            >
              {{ t('创建并发布') }}
            </a-button>
            <a-button
              v-else-if="editingAgent && !editingAgent.is_builtin"
              type="primary"
              @click="openPublish(editingAgent)"
            >
              {{ t('发布') }}
            </a-button>
          </template>
        </div>
      </template>
    </a-drawer>

    <!-- 发布 -->
    <a-modal
      v-model:open="publishOpen"
      :title="t('发布 Agent')"
      :confirm-loading="publishing"
      :ok-text="t('发布')"
      :cancel-text="t('取消')"
      width="480px"
      @ok="confirmPublish"
    >
      <p class="modal-hint">
        {{ t('发布会把当前配置固化成新版本；已发布的会话按版本快照运行。') }}
      </p>
      <a-textarea
        v-model:value="publishSummary"
        :rows="3"
        :maxlength="200"
        :placeholder="t('本次变更说明（可选）')"
      />
    </a-modal>

    <!-- 版本记录 -->
    <a-modal
      v-model:open="versionsOpen"
      :title="t('版本记录')"
      :footer="null"
      width="560px"
    >
      <a-spin :spinning="versionsLoading">
        <a-empty
          v-if="!versionsLoading && !versions.length"
          :description="t('暂无发布版本')"
        />
        <div
          v-else
          class="version-list"
        >
          <div
            v-for="version in versions"
            :key="version.id || version.version_no"
            class="version-row"
          >
            <div class="version-main">
              <span class="version-no">v{{ version.version_no }}</span>
              <span class="version-summary">{{ version.change_summary || t('无变更说明') }}</span>
            </div>
            <div class="version-meta">
              <code class="version-hash">{{ String(version.content_hash || '').slice(0, 12) }}</code>
              <span class="version-time">{{ version.published_at ? formatAppDateTime(version.published_at) : '' }}</span>
            </div>
          </div>
        </div>
      </a-spin>
    </a-modal>
  </div>
</template>

<style scoped>
.agents-panel { display: flex; flex-direction: column; gap: 12px; width: 100%; min-width: 0; }
.agents-tabs-wrap { display: flex; justify-content: center; }
.action-bar { display: flex; align-items: center; justify-content: space-between; gap: 12px; }
.section-title { font-size: 14px; font-weight: 600; color: #0f172a; }
.load-error { margin: 0; }

/* 窄栏表格配方（docs/architecture/2026-09-30-页面与列表布局规范.md 第 3 节）：
   table-layout: fixed + 逐列宽度 + 单元格省略 + 表头 nowrap。 */
.table-wrap { width: 100%; min-width: 0; }
.agent-table { width: 100%; table-layout: fixed; border-collapse: collapse; }
.agent-table th,
.agent-table td {
  padding: 8px 8px;
  border-bottom: 1px solid #f1f5f9;
  text-align: left;
  vertical-align: middle;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  font-size: 12.5px;
}
.agent-table th {
  font-size: 12px;
  font-weight: 600;
  color: #64748b;
  background: #f8fafc;
  border-bottom: 1px solid #e2e8f0;
}
.agent-table tbody tr:hover { background: #f8fafc; }
.col-name { min-width: 0; }
.name-btn {
  display: inline-flex; align-items: center; gap: 5px;
  max-width: 100%; min-width: 0;
  padding: 0; border: 0; background: transparent;
  color: #0f172a; font-size: 12.5px; font-weight: 600;
  cursor: pointer; text-align: left;
}
.name-btn:hover { color: #1d4ed8; }
.agent-icon { flex: 0 0 auto; font-size: 13px; line-height: 1; }
.agent-name { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.inline-tag {
  flex: 0 0 auto; font-size: 10px; font-weight: 400;
  padding: 0 5px; border-radius: 999px;
  background: #f1f5f9; color: #64748b;
}
.col-summary { color: #475569; }
.col-meta { color: #475569; }
.col-model { color: #475569; }
.col-time { color: #64748b; white-space: nowrap; }
.col-actions { white-space: nowrap; text-align: right; }
.row-link {
  padding: 0 3px; margin: 0;
  border: 0; background: transparent;
  color: #1d4ed8; font-size: 12px;
  cursor: pointer;
}
.row-link:hover { text-decoration: underline; }
.row-link:disabled { color: #cbd5e1; cursor: not-allowed; text-decoration: none; }
.pill {
  display: inline-block;
  padding: 0 6px; border-radius: 999px;
  font-size: 11px; line-height: 18px;
  background: #f1f5f9; color: #475569; white-space: nowrap;
}
.pill.is-ok { background: #f0fdf4; color: #15803d; }
.pill.is-draft { background: #f8fafc; color: #64748b; border: 1px solid #e2e8f0; }
.pill.is-muted { background: #f8fafc; color: #94a3b8; }

.pager { display: flex; justify-content: flex-end; padding-top: 10px; }

.readonly-banner {
  margin-bottom: 12px;
  padding: 8px 12px;
  border-radius: 8px;
  background: #f8fafc;
  border: 1px solid #e2e8f0;
  color: #475569;
  font-size: 12px;
  line-height: 1.6;
}
.form-row { display: flex; gap: 12px; align-items: flex-start; }
.form-row .grow { flex: 1 1 auto; min-width: 0; }
.form-row .icon-field { flex: 0 0 96px; }
.tool-mode { display: block; }
.field-hint { margin: 4px 0 6px; color: #94a3b8; font-size: 11.5px; line-height: 1.5; }
.tool-select { margin-top: 2px; }
.drawer-meta { color: #94a3b8; font-size: 11.5px; padding-top: 4px; }
.drawer-footer { display: flex; justify-content: flex-end; gap: 8px; }
.meta-sep { margin: 0 6px; }
.modal-hint { margin: 0 0 10px; color: #64748b; font-size: 12px; line-height: 1.6; }
.version-list { display: flex; flex-direction: column; }
.version-row {
  display: flex; align-items: center; justify-content: space-between; gap: 12px;
  padding: 8px 2px;
  border-bottom: 1px solid #f1f5f9;
}
.version-row:last-child { border-bottom: 0; }
.version-main { display: flex; align-items: center; gap: 8px; min-width: 0; }
.version-no { flex: 0 0 auto; font-size: 12px; font-weight: 600; color: #0f172a; }
.version-summary { font-size: 12px; color: #475569; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.version-meta { flex: 0 0 auto; display: flex; align-items: center; gap: 10px; }
.version-hash { font-size: 11px; color: #94a3b8; background: #f1f5f9; padding: 1px 5px; border-radius: 4px; }
.version-time { font-size: 11px; color: #94a3b8; }
</style>

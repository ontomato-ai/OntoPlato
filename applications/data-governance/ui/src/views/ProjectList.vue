<script setup>
import { ref, h, onMounted, computed, onBeforeUnmount, watch } from 'vue'
import { useRouter } from 'vue-router'
import { useProjectStore } from '@/stores/project'
import { useAuthzStore } from '@/stores/authz'
import { useUserStore } from '@/stores/user'
import { message, Modal } from 'ant-design-vue'
import {
  DeleteOutlined,
  EditOutlined,
  ExclamationCircleOutlined,
  FolderAddOutlined,
  ImportOutlined,
  InboxOutlined,
  LoadingOutlined,
  PlusOutlined,
  RollbackOutlined,
  SettingOutlined,
  StarFilled,
  StarOutlined,
  TeamOutlined,
} from '@ant-design/icons-vue'
import { buildProjectEntryRoute } from '@/utils/projectWorkspaceNavigation'
import ProjectCreateModal from '@/components/projects/ProjectCreateModal.vue'
import ProjectCompatibilityIssues from '@/components/projects/ProjectCompatibilityIssues.vue'
import { canRetryProjectCompatibility, useProjectCompatibility } from '@/composables/useProjectCompatibility.js'
import OntologyPackageImportModal from '@/components/ontology-package/OntologyPackageImportModal.vue'
import api from '@/api'
import { formatAppDateTime, formatRelativeAppTime } from '@/utils/time.js'
import { t } from '@/i18n'

const router = useRouter()
const projectStore = useProjectStore()
const authzStore = useAuthzStore()
const userStore = useUserStore()

// 状态筛选 + 搜索
const statusFilter = ref('active')
const searchKeyword = ref('')
const statusFilterOptions = [
  { label: t('进行中'), value: 'active' },
  { label: t('已归档'), value: 'archived' },
  { label: t('全部'), value: 'all' },
]
/** 用户 2026-09-30：状态 TAB 上直接带数量（替代原来单独那块「项目总数 / 已归档」统计）。 */
function countForStatus(value) {
  const list = projectStore.projects || []
  if (value === 'archived') return list.filter((p) => p.status === 'archived').length
  if (value === 'active') return list.filter((p) => p.status !== 'archived').length
  return list.length
}

// 分页
const currentPage = ref(1)
const pageSize = ref(12)

// 编辑对话框
const editModalVisible = ref(false)
const editingProject = ref(null)
const editForm = ref({ name: '', description: '', industry_template_name: '' })
const {
  result: editCompatibility,
  retrying: compatibilityRetrying,
  retryFailed: compatibilityRetryFailed,
  retry: retryCompatibility,
} = useProjectCompatibility(
  () => editModalVisible.value && userStore.isSuperuser ? editingProject.value?.id : null,
  {
    load: api.projects.getCompatibility,
    read: api.projects.getCompatibility,
    retry: api.projects.retryCompatibility,
  },
)
const compatibilityStatusLabels = {
  current: t('已是最新'),
  queued: t('待执行'),
  running: t('正在检查'),
  needs_review: t('待复核'),
  failed: t('检查失败'),
  not_checked: t('尚未检查'),
  unavailable: t('暂不可用'),
}

// 项目成员与权限弹框
const membersPermissionModalVisible = ref(false)
const membersPermissionProject = ref(null)
const membersPermissionLoading = ref(false)
const membersPermissionSaving = ref(false)
const projectMembers = ref([])
const projectRoleBindings = ref([])
const projectRoleOptions = ref([])
const memberRoleDrafts = ref({})
const addingMemberIds = ref([])
const availableMemberOptions = ref([])
const loadingAvailableMembers = ref(false)
let assignableUserSearchTimer = null
let assignableUserSearchRequestId = 0

const createModalVisible = ref(false)
// 本体迁移包导入：导入会新建项目，完成后刷新列表让新项目立刻出现
const packageImportOpen = ref(false)

const loading = ref(false)
const projectLoadError = ref('')
const relativeTimeNow = ref(Date.now())
let relativeTimeTimer = null
const platformStats = ref({
  project_count: null,
  datasource_count: null,
  ontology_count: null,
})

const archivedCount = computed(() => (projectStore.projects || []).filter(p => p.status === 'archived').length)
const username = computed(() => userStore.userInfo?.name || userStore.userInfo?.username || t('用户'))
const canAccessSystemSettings = computed(() => Boolean(
  userStore.isSuperuser || authzStore.hasSystemPermission('system.user.manage'),
))
const projectCount = computed(() => platformStats.value.project_count ?? projectStore.projects.length)

const filteredProjects = computed(() => {
  let result = (projectStore.projects || []).slice()
  // 收藏的排在前面
  result.sort((a, b) => {
    if (a.is_favorite && !b.is_favorite) return -1
    if (!a.is_favorite && b.is_favorite) return 1
    return 0
  })
  if (statusFilter.value !== 'all') {
    result = result.filter(p => p.status === statusFilter.value)
  }
  if (searchKeyword.value) {
    const keyword = searchKeyword.value.toLowerCase()
    result = result.filter(p =>
      p.name.toLowerCase().includes(keyword) ||
      (p.description && p.description.toLowerCase().includes(keyword))
    )
  }
  return result
})

const paginatedProjects = computed(() => {
  const start = (currentPage.value - 1) * pageSize.value
  return filteredProjects.value.slice(start, start + pageSize.value)
})


watch([statusFilter, searchKeyword], () => {
  currentPage.value = 1
})


const handleProjectClick = async (project) => {
  await router.push(buildProjectEntryRoute(project))
}

function canEditProject(projectId) {
  return Boolean(authzStore.currentUser?.is_superuser) || authzStore.hasProjectPermission(projectId, 'project.edit')
}

function canManageProjectMembers(projectId) {
  return Boolean(authzStore.currentUser?.is_superuser) ||
    authzStore.hasProjectPermission(projectId, 'project.member.manage') ||
    authzStore.hasProjectPermission(projectId, 'project.role.assign')
}

const handleEdit = (project) => {
  editingProject.value = project
  editForm.value = {
    name: project.name,
    description: project.description || '',
    industry_template_name: project.industry_template_name || '',
  }
  editModalVisible.value = true
}

const handleEditSubmit = async () => {
  if (!editForm.value.name.trim()) {
    message.error(t('项目名称不能为空'))
    return
  }

  try {
    loading.value = true
    await projectStore.updateProject(editingProject.value.id, {
      name: editForm.value.name,
      description: editForm.value.description,
    })
    message.success(t('项目更新成功'))
    editModalVisible.value = false
    await projectStore.fetchProjects()
  } catch (error) {
    message.error(error.message || t('项目更新失败'))
  } finally {
    loading.value = false
  }
}

const projectRoleBindingsByUser = computed(() => {
  const mapping = {}
  for (const binding of projectRoleBindings.value) {
    if (!mapping[binding.user_id]) mapping[binding.user_id] = []
    mapping[binding.user_id].push(binding)
  }
  return mapping
})

function buildProjectMemberRows(members = []) {
  return members.map(member => ({
    id: member.id,
    userId: member.user_id,
    name: member.user?.full_name || member.user?.username || t('未知用户'),
    username: member.user?.username || '',
    joinedAt: member.joined_at || member.created_at,
    projectRoleIds: (projectRoleBindingsByUser.value[member.user_id] || []).map(item => item.role_id),
  }))
}

function mergeSelectedAssignableUserOptions(options) {
  const selectedIds = new Set(addingMemberIds.value)
  const merged = new Map(
    availableMemberOptions.value
      .filter(option => selectedIds.has(option.value))
      .map(option => [option.value, option])
  )
  for (const option of options) merged.set(option.value, option)
  availableMemberOptions.value = [...merged.values()]
}

async function loadAssignableUsers(keyword = '') {
  const requestId = ++assignableUserSearchRequestId
  const normalizedKeyword = String(keyword || '').trim()
  loadingAvailableMembers.value = true
  try {
    const users = await api.users.list({
      keyword: normalizedKeyword || undefined,
      page: 1,
      page_size: 50,
    })
    if (requestId !== assignableUserSearchRequestId) return
    const existingUserIds = new Set(projectMembers.value.map(member => member.userId))
    mergeSelectedAssignableUserOptions((users || [])
      .filter(user => !existingUserIds.has(user.id))
      .map(user => ({
        label: `${user.full_name || user.username} (${user.username})`,
        value: user.id,
      })))
  } catch (error) {
    if (requestId === assignableUserSearchRequestId) mergeSelectedAssignableUserOptions([])
  } finally {
    if (requestId === assignableUserSearchRequestId) loadingAvailableMembers.value = false
  }
}

function searchAssignableUsers(keyword) {
  clearTimeout(assignableUserSearchTimer)
  assignableUserSearchTimer = setTimeout(() => {
    loadAssignableUsers(keyword)
  }, 250)
}

function clearAssignableUserSearch() {
  clearTimeout(assignableUserSearchTimer)
  assignableUserSearchTimer = null
}

async function loadProjectMembersPermissions(project = membersPermissionProject.value) {
  if (!project?.id) return
  membersPermissionLoading.value = true
  try {
    const [members, bindings, roles] = await Promise.all([
      api.projects.getMembers(project.id),
      api.projects.getRoleBindings(project.id),
      api.rbac.listRoles('project'),
    ])
    projectRoleBindings.value = bindings || []
    projectRoleOptions.value = (roles || [])
      .filter(role => role.is_active !== false)
      .map(role => ({ label: role.name, value: role.id }))
    projectMembers.value = buildProjectMemberRows(members || [])
    memberRoleDrafts.value = projectMembers.value.reduce((drafts, member) => {
      drafts[member.userId] = [...member.projectRoleIds]
      return drafts
    }, {})
    await loadAssignableUsers()
  } catch (error) {
    message.error(error?.message || t('加载项目成员与权限失败'))
  } finally {
    membersPermissionLoading.value = false
  }
}

onBeforeUnmount(clearAssignableUserSearch)

async function handleMembersPermission(project) {
  membersPermissionProject.value = project
  addingMemberIds.value = []
  membersPermissionModalVisible.value = true
  await loadProjectMembersPermissions(project)
}

async function addSelectedProjectMembers() {
  if (!membersPermissionProject.value?.id) return
  if (addingMemberIds.value.length === 0) {
    message.warning(t('请至少选择一名用户'))
    return
  }
  membersPermissionSaving.value = true
  try {
    await Promise.all(
      addingMemberIds.value.map(userId =>
        api.projects.addMember(membersPermissionProject.value.id, { user_id: userId })
      )
    )
    addingMemberIds.value = []
    await loadProjectMembersPermissions()
    message.success(t('成员添加成功'))
  } catch (error) {
    message.error(error?.message || t('添加成员失败'))
  } finally {
    membersPermissionSaving.value = false
  }
}

async function removeProjectMember(record) {
  if (!membersPermissionProject.value?.id) return
  Modal.confirm({
    title: t('确认移除'),
    content: t('确定要将该成员移出本项目吗？移除后其将失去对本项目的所有访问权限。'),
    okType: 'danger',
    async onOk() {
      membersPermissionSaving.value = true
      try {
        await api.projects.removeMember(membersPermissionProject.value.id, record.userId)
        await loadProjectMembersPermissions()
        message.success(t('成员已移除'))
      } catch (error) {
        message.error(error?.message || t('移除成员失败'))
      } finally {
        membersPermissionSaving.value = false
      }
    },
  })
}

async function saveProjectMembersPermissions() {
  if (!membersPermissionProject.value?.id) return
  membersPermissionSaving.value = true
  try {
    const operations = []
    for (const member of projectMembers.value) {
      const currentBindings = projectRoleBindingsByUser.value[member.userId] || []
      const currentRoleIds = currentBindings.map(item => item.role_id)
      const nextRoleIds = memberRoleDrafts.value[member.userId] || []
      const toAdd = nextRoleIds.filter(roleId => !currentRoleIds.includes(roleId))
      const toRemove = currentBindings.filter(binding => !nextRoleIds.includes(binding.role_id))

      operations.push(
        ...toAdd.map(roleId => api.projects.addRoleBinding(membersPermissionProject.value.id, {
          user_id: member.userId,
          role_id: roleId,
          granted_reason: 'project_list_member_permission_modal',
        })),
        ...toRemove.map(binding => api.projects.removeRoleBinding(membersPermissionProject.value.id, binding.id))
      )
    }
    await Promise.all(operations)
    await loadProjectMembersPermissions()
    message.success(t('成员权限已保存'))
  } catch (error) {
    message.error(error?.message || t('保存成员权限失败'))
  } finally {
    membersPermissionSaving.value = false
  }
}

const handleArchive = async (project) => {
  Modal.confirm({
    title: t('确认归档'),
    icon: h(ExclamationCircleOutlined),
    content: t('确定要归档项目"{0}"吗？归档后项目将不再显示在活跃列表中，但可以随时恢复。', [project.name]),
    okText: t('确认归档'),
    cancelText: t('取消'),
    onOk: async () => {
      try {
        loading.value = true
        await projectStore.updateProject(project.id, { status: 'archived' })
        message.success(t('项目已归档'))
        await projectStore.fetchProjects()
      } catch (error) {
        message.error(error.message || t('归档失败'))
      } finally {
        loading.value = false
      }
    }
  })
}

const handleUnarchive = async (project) => {
  try {
    loading.value = true
    await projectStore.updateProject(project.id, { status: 'active' })
    message.success(t('项目已恢复'))
    await projectStore.fetchProjects()
  } catch (error) {
    message.error(error.message || t('恢复失败'))
  } finally {
    loading.value = false
  }
}

async function handleToggleFavorite(project) {
  const newState = !project.is_favorite
  project.is_favorite = newState
  try {
    await projectStore.toggleFavorite(project.id, newState)
  } catch {
    project.is_favorite = !newState
    message.error(t('操作失败，请重试'))
  }
}

const handleDelete = async (project) => {
  Modal.confirm({
    title: t('确认删除'),
    icon: h(ExclamationCircleOutlined),
    content: h('div', [
      h('p', { style: 'margin-bottom: 12px; color: #ff4d4f; font-weight: 500;' }, t('⚠️ 危险操作')),
      h('p', { style: 'margin-bottom: 8px;' }, t('确定要删除项目"{0}"吗？', [project.name])),
      h('p', { style: 'margin-bottom: 8px; color: #666;' }, t('此操作将永久删除：')),
      h('ul', { style: 'margin: 0; padding-left: 20px; color: #666;' }, [
        h('li', t('所有数据来源配置')),
        h('li', t('所有本体模型')),
        h('li', t('所有映射规则')),
        h('li', t('所有同步任务记录'))
      ]),
      h('p', { style: 'margin-top: 12px; color: #ff4d4f;' }, t('此操作不可恢复！'))
    ]),
    okText: t('确认删除'),
    okType: 'danger',
    cancelText: t('取消'),
    onOk: async () => {
      try {
        loading.value = true
        await projectStore.deleteProject(project.id)
        message.success(t('项目删除成功'))
        await projectStore.fetchProjects()
      } catch (error) {
        message.error(error.message || t('项目删除失败'))
      } finally {
        loading.value = false
      }
    }
  })
}

function openCreateModal() {
  createModalVisible.value = true
}

async function handleProjectCreated(savedProject) {
  await router.push(buildProjectEntryRoute(savedProject))
}

async function handlePackageImported(result) {
  // 用户 2026-10-19：导入成功即已新建项目 —— 刷新列表后直接进入新项目；
  // warnings / 待补填凭据由弹框内的通知带出（弹框已自动关闭）。
  await projectStore.fetchProjects()
  const projectId = Number(result?.project_id || 0)
  if (!projectId) return
  await router.push(buildProjectEntryRoute(projectId))
}

async function loadPlatformStats() {
  try {
    const res = await api.platform.getOverview()
    const data = res?.data || res || {}
    const stats = data.stats || {}
    platformStats.value = {
      project_count: Number.isFinite(Number(stats.project_count)) ? Number(stats.project_count) : null,
      datasource_count: Number.isFinite(Number(stats.datasource_count)) ? Number(stats.datasource_count) : null,
      ontology_count: Number.isFinite(Number(stats.ontology_count)) ? Number(stats.ontology_count) : null,
    }
  } catch {
    // The project list remains usable when the optional aggregate request fails.
    platformStats.value = {
      project_count: null,
      datasource_count: null,
      ontology_count: null,
    }
  }
}

onMounted(async () => {
  relativeTimeTimer = setInterval(() => {
    relativeTimeNow.value = Date.now()
  }, 60 * 1000)
  loading.value = true
  projectLoadError.value = ''
  try {
    await Promise.all([
      authzStore.ensureLoaded(),
      loadPlatformStats(),
      projectStore.fetchProjects(),
    ])
  } catch (error) {
    projectLoadError.value = error?.message || t('加载项目列表失败')
    message.error(t('加载项目列表失败'))
  } finally {
    loading.value = false
  }
})

onBeforeUnmount(() => clearInterval(relativeTimeTimer))

/**
 * 用户 2026-10-20：项目上有后台任务（迁移包导入后的映射规则编译）时，
 * 项目卡片名称旁显示转圈；这里低频刷新列表，任务结束后转圈自动消失。
 */
const projectCardBackgroundTasks = computed(() => {
  return (projectStore.projects || [])
    .filter((project) => project?.background_task?.status === 'running')
    .map((project) => Number(project.id))
})
let backgroundTaskRefreshTimer = null
watch(
  projectCardBackgroundTasks,
  (ids) => {
    if (backgroundTaskRefreshTimer) {
      clearTimeout(backgroundTaskRefreshTimer)
      backgroundTaskRefreshTimer = null
    }
    if (!ids.length) return
    backgroundTaskRefreshTimer = setTimeout(async () => {
      backgroundTaskRefreshTimer = null
      if (!projectCardBackgroundTasks.value.length) return
      try {
        await projectStore.fetchProjects()
      } catch {
        // 下一轮再试；后台任务本身不受影响。
      }
    }, 8000)
  },
  { immediate: true },
)
onBeforeUnmount(() => {
  if (backgroundTaskRefreshTimer) {
    clearTimeout(backgroundTaskRefreshTimer)
    backgroundTaskRefreshTimer = null
  }
})
</script>

<template>
  <div class="project-list-container" data-ai-guide="project-list">
    <!-- 用户 2026-09-30：**状态 TAB 提到页面最顶部**（对齐知识资产 / 资料库那种"顶部标签条"），
         标题与动作、搜索放到它下面一行。 -->
    <div
      v-if="projectStore.projects.length > 0"
      class="pm-status-strip"
    >
      <div
        class="status-segmented"
        role="tablist"
        :aria-label="$t('项目状态筛选')"
      >
        <button
          v-for="option in statusFilterOptions"
          :key="option.value"
          type="button"
          class="status-segment"
          :class="{ active: statusFilter === option.value }"
          role="tab"
          :aria-selected="statusFilter === option.value"
          @click="statusFilter = option.value"
        >
          {{ option.label }}
          <span class="status-segment-count">{{ countForStatus(option.value) }}</span>
        </button>
      </div>
    </div>
    <header
      v-if="projectStore.projects.length > 0"
      class="project-header"
    >
      <!-- 用户 2026-09-30：**去掉「项目管理」标题**；搜索不再单独占一行，与操作按钮同一行（搜索在左、按钮在右）。 -->
      <a-input-search
        v-if="projectStore.projects.length > 0"
        v-model:value="searchKeyword"
        :placeholder="$t('搜索项目名称或描述')"
        class="header-search"
        allow-clear
      />
      <div class="header-actions">
        <a-button @click="packageImportOpen = true">
          <ImportOutlined /> {{ $t('导入本体迁移包') }} </a-button>
        <a-button
          type="primary"
          data-ai-guide="create-project"
          @click="openCreateModal"
        >
          <PlusOutlined /> {{ $t('新建项目') }} </a-button>
      </div>
    </header>

    <div class="content-wrapper">
      <!-- 用户 2026-09-30：原来这里单独放一行搜索框，现已并入上面的页头行；状态 TAB 在页面最顶部。 -->
      <div class="project-card-shell">
        <!-- 骨架屏加载 -->
        <!-- 用户 2026-09-30：**骨架屏按最新列表行重做**。
             原来还是旧卡片的形状（标题/编号/描述 + **三个统计块** + 元信息/操作），
             而新版行已经去掉统计块、改成「首字方块 + 名称/元信息两行 + 右侧操作」——
             骨架屏必须与真实行一一对应，否则加载时会"闪"成另一个布局。 -->
        <div
          v-if="loading"
          class="project-card-grid"
          :aria-label="$t('正在加载项目')"
        >
          <article
            v-for="item in 6"
            :key="item"
            class="project-card project-card--skeleton"
          >
            <span class="skeleton-avatar" />
            <div class="skeleton-main">
              <span class="skeleton-line skeleton-line--title" />
              <span class="skeleton-line skeleton-line--meta" />
              <!-- 第三行对应真实行的「描述」：补上它骨架行高才与真实行一致（实测 60 → 71），加载完成不跳动。 -->
              <span class="skeleton-line skeleton-line--desc" />
            </div>
            <div class="skeleton-actions">
              <span class="skeleton-line skeleton-line--action" />
            </div>
          </article>
        </div>
        <div
          v-else-if="projectLoadError"
          class="empty-cell error-cell"
        >
          {{ projectLoadError }}
        </div>
        <section
          v-else-if="projectStore.projects.length === 0"
          class="first-project-state"
        >
          <!-- 用户 2026-10-19：零项目页面不再用"大描边卡片 + 左右两栏 + 步骤列表 + 流程条"，
               那种排版在嵌入右栏时就是一大块空洞。改成居中的极简欢迎：标记 + 标题 + 一句话 +
               两个动作 + 一行流程注脚，用留白承担版式，不用边框和色块堆砌。 -->
          <div class="first-project-inner">
            <span
              class="first-project-mark"
              aria-hidden="true"
            >
              <FolderAddOutlined />
            </span>
            <h2>{{ $t('从第一个项目开始治理数据') }}</h2>
            <p>{{ $t('创建项目，上传资料或连接数据库；AI 会帮你整理对象、关系、规则与同步路径。') }}</p>
            <div class="first-project-actions">
              <a-button
                type="primary"
                size="large"
                data-ai-guide="create-project"
                @click="openCreateModal"
              >
                <PlusOutlined /> {{ $t('新建项目') }}
              </a-button>
              <a-button
                size="large"
                @click="packageImportOpen = true"
              >
                <ImportOutlined /> {{ $t('导入本体迁移包') }}
              </a-button>
            </div>
            <div class="first-project-flow">
              <span>{{ $t('连接数据') }}</span>
              <i aria-hidden="true" />
              <span>{{ $t('形成模型') }}</span>
              <i aria-hidden="true" />
              <span>{{ $t('发布使用') }}</span>
            </div>
            <div
              v-if="canAccessSystemSettings"
              class="empty-admin-hint"
            >
              <SettingOutlined />
              <span>{{ $t('管理员可先配置 AI 能力') }}</span>
              <a-button
                type="link"
                @click="router.push({ name: 'platform-settings-ai' })"
              > {{ $t('去配置') }} </a-button>
            </div>
          </div>
        </section>
        <div
          v-else-if="filteredProjects.length === 0"
          class="empty-cell"
        > {{ $t('没有符合当前筛选条件的项目') }} </div>
        <div
          v-else
          class="project-card-grid"
        >
          <article
            v-for="project in paginatedProjects"
            :key="project.id"
            class="project-card"
            @click="handleProjectClick(project)"
          >
            <!-- 用户 2026-09-30：**重排为"项目列表行"**。
                 原来（实测）行高只有 42px、padding 6/12，项目名 + #id + 创建人 + 收藏 + 创建时间 + 4 个图标
                 **全挤在一行**，看起来像密集表格行而不像项目列表。现在：
                 左=项目首字方块（视觉锚点）；中=名称 + 一行元信息（#id · 创建人 · 创建于 · 行业模板）+ 描述；
                 右=收藏与操作（hover 才显色）。 -->
            <span
              class="project-card-avatar"
              aria-hidden="true"
            >{{ (project.name || '?').trim().charAt(0) }}</span>

            <div class="project-card-main">
              <div class="project-card-line1">
                <strong class="project-card-name" :title="project.name">{{ project.name }}</strong>
                <span class="project-card-model-counts">
                  <span>{{ $t('数据域') }} {{ project.domain_count }}</span>
                  <span>{{ $t('对象') }} {{ project.class_count }}</span>
                </span>
                <!-- 用户 2026-10-20：迁移包导入后的后台编译进行中 → 卡片名称旁转圈，完成后自动消失。 -->
                <a-tooltip
                  v-if="project.background_task?.status === 'running'"
                  :title="project.background_task?.label || $t('映射规则编译中')"
                >
                  <span class="project-card-task-spin" :aria-label="$t('后台任务进行中')">
                    <LoadingOutlined />
                  </span>
                </a-tooltip>
                <span
                  v-if="project.status === 'archived'"
                  class="project-card-badge project-card-badge-archived"
                > {{ $t('已归档') }} </span>
              </div>

              <div class="project-card-line2">
                <span class="project-card-id">#{{ project.id }}</span>
                <small
                  v-if="project.creator_name"
                  class="project-card-owner"
                > {{ project.creator_name }} </small>
                <span
                  v-if="project.created_at"
                  class="project-card-activity"
                  :title="$t('创建时间：{0}', [formatAppDateTime(project.created_at)])"
                > {{ $t('创建于') }} {{ formatRelativeAppTime(project.created_at, relativeTimeNow) }} </span>
                <span
                  v-if="project.industry_template_name"
                  class="project-card-template"
                  :title="project.industry_template_name"
                > {{ project.industry_template_name }} </span>
              </div>

              <p
                v-if="project.description"
                class="project-card-desc"
                :title="project.description"
              > {{ project.description }} </p>
            </div>

            <div class="project-card-actions">
              <a-tooltip :title="project.is_favorite ? $t('取消收藏') : $t('收藏项目')">
                <button
                  type="button"
                  class="star-btn"
                  :class="{ starred: project.is_favorite }"
                  :aria-label="project.is_favorite ? $t('取消收藏') : $t('收藏项目')"
                  :aria-pressed="project.is_favorite"
                  @click.stop="handleToggleFavorite(project)"
                >
                  <StarFilled v-if="project.is_favorite" />
                  <StarOutlined v-else />
                </button>
              </a-tooltip>
              <div class="action-buttons">
                <a-tooltip
                  v-if="canEditProject(project.id)"
                  :title="$t('编辑项目')"
                >
                  <a-button
                    type="text"
                    size="small"
                    :aria-label="$t('编辑项目')"
                    @click.stop="handleEdit(project)"
                  >
                    <EditOutlined />
                  </a-button>
                </a-tooltip>
                <a-tooltip
                  v-if="canManageProjectMembers(project.id)"
                  :title="$t('成员权限')"
                >
                  <a-button
                    type="text"
                    size="small"
                    :aria-label="$t('成员权限')"
                    @click.stop="handleMembersPermission(project)"
                  >
                    <TeamOutlined />
                  </a-button>
                </a-tooltip>
                <a-tooltip
                  v-if="project.status === 'active' && canEditProject(project.id)"
                  :title="$t('归档项目')"
                >
                  <a-button
                    type="text"
                    size="small"
                    :aria-label="$t('归档项目')"
                    @click.stop="handleArchive(project)"
                  >
                    <InboxOutlined />
                  </a-button>
                </a-tooltip>
                <a-tooltip
                  v-else-if="canEditProject(project.id)"
                  :title="$t('恢复项目')"
                >
                  <a-button
                    type="text"
                    size="small"
                    :aria-label="$t('恢复项目')"
                    @click.stop="handleUnarchive(project)"
                  >
                    <RollbackOutlined />
                  </a-button>
                </a-tooltip>
                <a-tooltip
                  v-if="canEditProject(project.id)"
                  :title="$t('删除项目')"
                >
                  <a-button
                    type="text"
                    size="small"
                    danger
                    :aria-label="$t('删除项目')"
                    @click.stop="handleDelete(project)"
                  >
                    <DeleteOutlined />
                  </a-button>
                </a-tooltip>
              </div>
            </div>
          </article>
        </div>

        <!-- 分页：用户 2026-09-30 统一为 **antd `a-pagination`**（布局规范：small、不显示页大小、
             「共 N 项」、底部右对齐）——原来这里是自绘的「共 N 个项目，第 X / Y 页 + 12/24/48 条/页」。 -->
        <div
          v-if="filteredProjects.length > 0"
          class="pagination-footer"
        >
          <a-pagination
            v-model:current="currentPage"
            v-model:page-size="pageSize"
            :total="filteredProjects.length"
            size="small"
            :show-size-changer="true"
            :page-size-options="['10', '20', '50', '100']"
            :show-total="(total) => $t('共 \u007b0\u007d 项', [total])"
          />
        </div>
      </div>
    </div>

    <!-- 编辑项目对话框 -->
    <a-modal
      v-model:open="editModalVisible"
      :title="$t('编辑项目')"
      :confirm-loading="loading"
      width="560px"
      @ok="handleEditSubmit"
    >
      <a-form
        :label-col="{ span: 4 }"
        :wrapper-col="{ span: 20 }"
        style="margin-top: 24px;"
      >
        <a-form-item
          :label="$t('项目名称')"
          required
        >
          <a-input
            v-model:value="editForm.name"
            :placeholder="$t('请输入项目名称')"
            :maxlength="100"
            show-count
          />
        </a-form-item>
        <a-form-item :label="$t('项目描述')">
          <a-textarea
            v-model:value="editForm.description"
            :placeholder="$t('请输入项目描述')"
            :rows="4"
            :maxlength="500"
            show-count
          />
        </a-form-item>
        <a-form-item
          v-if="editForm.industry_template_name"
          :label="$t('行业模板')"
        >
          <a-tag color="blue">
            {{ editForm.industry_template_name }}
          </a-tag>
        </a-form-item>
        <a-form-item
          v-if="userStore.isSuperuser && editCompatibility"
          :label="$t('兼容性检查')"
        >
          <a-tag>{{ compatibilityStatusLabels[editCompatibility.status] }}</a-tag>
          <span v-if="editCompatibility.pending_count > 0">
            {{ $t('待处理 {0} 项', [editCompatibility.pending_count]) }}
          </span>
          <span v-if="editCompatibility.issue_count > 0">
            {{ $t('待复核 {0} 项', [editCompatibility.issue_count]) }}
          </span>
          <a-button
            v-if="canRetryProjectCompatibility(editCompatibility.status)"
            size="small"
            :disabled="compatibilityRetrying"
            @click="retryCompatibility"
          >{{ $t('重试') }}</a-button>
          <div v-if="editCompatibility.status === 'failed' && editCompatibility.error_code">
            <code>{{ editCompatibility.error_code }}</code>
          </div>
          <div v-if="compatibilityRetryFailed" role="status">{{ $t('重试失败，请稍后再试。') }}</div>
          <ProjectCompatibilityIssues :issues="editCompatibility.issues" />
        </a-form-item>
      </a-form>
    </a-modal>

    <a-modal
      v-model:open="membersPermissionModalVisible"
      :title="$t('项目成员与权限')"
      width="860px"
      :confirm-loading="membersPermissionSaving"
      :ok-text="$t('保存')"
      :cancel-text="$t('关闭')"
      @ok="saveProjectMembersPermissions"
      @cancel="clearAssignableUserSearch"
    >
      <section class="member-permission-modal">
        <header class="member-permission-head">
          <div>
            <strong>{{ membersPermissionProject?.name || $t('当前项目') }}</strong>
            <span>{{ $t('查看项目成员，并为成员分配项目级角色权限。') }}</span>
          </div>
        </header>

        <div class="member-add-row">
          <a-select
            v-model:value="addingMemberIds"
            mode="multiple"
            style="width: 100%;"
            :placeholder="$t('选择要加入项目的用户')"
            :options="availableMemberOptions"
            :loading="loadingAvailableMembers"
            show-search
            :filter-option="false"
            @search="searchAssignableUsers"
          />
          <a-button
            type="primary"
            :loading="membersPermissionSaving"
            @click="addSelectedProjectMembers"
          > {{ $t('添加成员') }} </a-button>
        </div>

        <a-table
          :data-source="projectMembers"
          :pagination="false"
          :loading="membersPermissionLoading"
          row-key="userId"
          class="member-permission-table"
        >
          <a-table-column
            key="user"
            :title="$t('成员')"
            width="260px"
          >
            <template #default="{ record }">
              <div class="member-user-cell">
                <div class="member-avatar">
                  {{ (record.name || 'U').charAt(0).toUpperCase() }}
                </div>
                <div>
                  <strong>{{ record.name || $t('未知用户') }}</strong>
                  <span>@{{ record.username || '—' }}</span>
                </div>
              </div>
            </template>
          </a-table-column>
          <a-table-column
            key="roles"
            :title="$t('项目角色权限')"
          >
            <template #default="{ record }">
              <a-select
                v-model:value="memberRoleDrafts[record.userId]"
                mode="multiple"
                style="width: 100%;"
                :options="projectRoleOptions"
                :placeholder="$t('分配项目角色')"
              />
            </template>
          </a-table-column>
          <a-table-column
            key="action"
            :title="$t('操作')"
            width="90px"
          >
            <template #default="{ record }">
              <a-button
                danger
                size="small"
                :disabled="membersPermissionSaving"
                @click="removeProjectMember(record)"
              > {{ $t('移除') }} </a-button>
            </template>
          </a-table-column>
        </a-table>
      </section>
    </a-modal>
    <ProjectCreateModal
      v-model:open="createModalVisible"
      @created="handleProjectCreated"
    />

    <OntologyPackageImportModal
      v-model:open="packageImportOpen"
      @imported="handlePackageImported"
    />
  </div>
</template>

<style scoped>
.project-list-container {
  max-width: 1200px;
  margin: 0 auto;
  /* 用户 2026-09-30（布局规范 §1）：页面留白统一 **14px 16px 12px**（原来是 24px，
     实测把顶部 TAB 顶到距顶 24px+4px=28px，规范要求 ≈14px）。这一条是 padding 的"最后生效"声明。 */
  padding: 14px 16px 12px;
}

.welcome-band {
  position: relative;
  isolation: isolate;
  overflow: hidden;
  min-height: 84px;
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 20px;
  margin-bottom: 12px;
  padding: 14px 20px;
  border: 1px solid #e2e8f0;
  border-radius: 12px;
  background: #ffffff;
  box-shadow: 0 1px 2px rgba(15, 23, 42, 0.03);}

.welcome-content {
  position: relative;
  z-index: 1;
  min-width: 0;
  display: flex;
  align-items: center;
}

.welcome-copy {
  min-width: 0;
}

.welcome-copy h1 {
  margin: 0;
  color: #0f172a;
  font-size: 20px;
  font-weight: 700;
  line-height: 1.3;
}

.welcome-copy p {
  margin: 4px 0 0;
  color: #64748b;
  font-size: 13px;
  line-height: 1.4;
}

.welcome-band > :deep(.ant-btn-primary) {
  position: relative;
  z-index: 1;
  flex-shrink: 0;
  height: 36px;
  background: #4F46E5;
  border-color: #4F46E5;
}
.welcome-band > :deep(.ant-btn-primary:hover) {
  background: #4338CA;
  border-color: #4338CA;
}

.content-wrapper {
  display: flex;
  flex-direction: column;
  gap: 12px;
}

/* 摘要与筛选 */
.project-summary-panel {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 16px;
  padding: 14px 18px;
  background: #ffffff;
  border: 1px solid #e2e8f0;
  border-radius: 12px;
  box-shadow: 0 1px 2px rgba(15, 23, 42, 0.03);
}

.project-summary-counts {
  display: flex;
  align-items: center;
  gap: 10px;
  min-width: 0;
  flex-wrap: wrap;
}

.summary-count-item {
  min-width: 88px;
  padding: 2px 12px;
  background: transparent;
}

.summary-count-label {
  display: block;
  margin-bottom: 2px;
  color: #94a3b8;
  font-size: 12px;
}

.summary-count-item strong {
  color: #0f172a;
  font-size: 18px;
  font-weight: 700;
}

.summary-count-item .summary-muted {
  color: #64748b;
}

.project-summary-controls {
  display: flex;
  align-items: center;
  gap: 10px;
}

.status-segmented {
  display: inline-flex;
  align-items: center;
  gap: 3px;
  padding: 3px;
  border: 1px solid #e2e8f0;
  border-radius: 10px;
  background: #f5f7fa;
}

.status-segment {
  min-width: 58px;
  height: 30px;
  padding: 0 12px;
  border: 0;
  border-radius: 8px;
  background: transparent;
  color: #64748b;
  cursor: pointer;
  font-size: 13px;
  font-weight: 600;
  transition: background 0.16s, box-shadow 0.16s, color 0.16s;
}

.status-segment:hover {
  color: #4F46E5;
}

.status-segment.active {
  background: #fff;
  color: #4F46E5;
  box-shadow: 0 1px 2px rgba(15, 23, 42, 0.06);
}

/* 项目卡片 */
.project-card-shell {
  border: 0;
  background: transparent;
  box-shadow: none;
}

.project-card-grid {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  grid-auto-rows: max-content;
  gap: 12px;
  padding: 0;
  background: transparent;
}

.project-card {
  min-width: 0;
  display: flex;
  flex-direction: column;
  border: 1px solid #e2e8f0;
  border-radius: 10px;
  overflow: hidden;
  background: #ffffff;
  cursor: pointer;
  box-shadow: 0 1px 2px rgba(15, 23, 42, 0.03);
  transition: border-color 0.18s, box-shadow 0.18s, transform 0.18s;
}

.project-card:hover {
  border-color: #cbd5e1;
  box-shadow: 0 8px 20px rgba(15, 23, 42, 0.07);
  transform: translateY(-1px);
}

/* 骨架屏卡片 */
.project-card-skeleton {
  min-width: 0;
  min-height: 198px;
  display: flex;
  flex-direction: column;
  border: 1px solid #e2e8f0;
  border-radius: 10px;
  overflow: hidden;
  background: #ffffff;
  pointer-events: none;
}

.skeleton-card-header {
  display: grid;
  gap: 6px;
  padding: 16px 18px 10px;
}

.skeleton-card-stats {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 14px;
  padding: 10px 18px 14px;
}

.skeleton-card-footer {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  padding: 7px 10px 9px 18px;
  margin-top: auto;
}

.skeleton-line,
.skeleton-stat {
  position: relative;
  overflow: hidden;
  border-radius: 999px;
  background: #e8edf4;
}

.skeleton-line::after,
.skeleton-stat::after {
  content: "";
  position: absolute;
  inset: 0;
  transform: translateX(-100%);
  background: linear-gradient(90deg, transparent, rgba(255, 255, 255, 0.76), transparent);
  animation: projectSkeletonShimmer 1.35s ease-in-out infinite;
}

.skeleton-line--title {
  width: 62%;
  height: 16px;
}

.skeleton-line--id {
  width: 28%;
  height: 11px;
}

.skeleton-line--desc {
  width: 82%;
  height: 12px;
}

.skeleton-line--meta {
  width: 110px;
  height: 12px;
}

.skeleton-line--action {
  width: 28px;
  height: 28px;
  border-radius: 6px;
}

.skeleton-stat {
  display: block;
  height: 42px;
  border-radius: 6px;
}

@keyframes projectSkeletonShimmer {
  to {
    transform: translateX(100%);
  }
}

@media (prefers-reduced-motion: reduce) {
  .skeleton-line::after,
  .skeleton-stat::after {
    animation: none;
  }
}

.project-card-header {
  min-width: 0;
  display: grid;
  grid-template-columns: minmax(0, 1fr) auto;
  align-items: start;
  gap: 12px;
  padding: 16px 18px 10px;
}

.project-card-header-actions {
  display: flex;
  align-items: center;
  gap: 6px;
}

.project-card-title {
  min-width: 0;
  display: grid;
  gap: 3px;
}

.project-card-title strong {
  overflow: hidden;
  color: #1e293b;
  font-size: 16px;
  font-weight: 700;
  line-height: 22px;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.project-card-id {
  width: fit-content;
  max-width: 100%;
  padding: 0;
  background: transparent;
  color: #64748b;
  font-size: 11px;
  font-style: normal;
  font-weight: 500;
  line-height: 18px;
}

.project-card-title span {
  display: block;
  overflow: hidden;
  color: #64748b;
  font-size: 12px;
  line-height: 18px;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.project-card-owner {
  width: fit-content;
  max-width: 100%;
  display: inline-flex;
  align-items: center;
  gap: 5px;
  overflow: hidden;
  color: #94a3b8;
  font-size: 11px;
  font-style: normal;
  font-weight: 400;
  line-height: 16px;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.project-card-meta {
  min-height: 28px;
  min-width: 0;
  margin: 0;
  flex: 1 1 auto;
  display: flex;
  align-items: center;
  flex-wrap: nowrap;
  gap: 8px;
  overflow: hidden;
  padding: 0;
  background: transparent;
}

.project-card-activity {
  flex: 0 1 auto;
  display: inline-flex;
  align-items: center;
  gap: 5px;
  overflow: hidden;
  min-width: 0;
  color: #64748b;
  font-size: 12px;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.project-card-activity em {
  color: #94a3b8;
  font-size: 11px;
  font-style: normal;
}

.project-card-template {
  overflow: hidden;
  min-width: 0;
  flex: 1 1 auto;
  color: #64748b;
  font-size: 12px;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.project-card-stats {
  min-height: 58px;
  margin: 0;
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  align-items: start;
  gap: 14px;
  padding: 10px 18px 14px;
}

.project-card-stat {
  min-width: 0;
  display: grid;
  gap: 2px;
  white-space: nowrap;
}

.project-card-stat strong {
  overflow: hidden;
  color: #1e293b;
  font-size: 18px;
  font-weight: 700;
  line-height: 24px;
  text-overflow: ellipsis;
}

.project-card-stat em {
  color: #94a3b8;
  font-size: 11px;
  font-style: normal;
}

.empty-cell {
  text-align: center;
  color: #94a3b8;
  padding: 40px 16px !important;
  border: 1px solid #e2e8f0;
  border-radius: 12px;
  background: #ffffff;
}

.error-cell {
  color: #b42318;
}

.first-project-state {
  display: grid;
  grid-template-columns: minmax(0, 1.15fr) minmax(280px, 0.85fr);
  gap: 24px;
  padding: 28px;
  border: 1px solid #e5e7eb;
  border-radius: 12px;
  background: #ffffff;
  box-shadow: 0 1px 2px rgba(15, 23, 42, 0.03);
}

.empty-guide-main {
  min-width: 0;
  display: flex;
  flex-direction: column;
  align-items: flex-start;
  justify-content: center;
  padding: 8px 12px 8px 4px;
}

.empty-guide-kicker {
  display: inline-flex;
  align-items: center;
  min-height: 24px;
  margin-bottom: 12px;
  padding: 0 9px;
  border-radius: 6px;
  background: #ecfeff;
  color: #0e7490;
  font-size: 11px;
  font-weight: 700;
}

.empty-guide-main h2 {
  margin: 0;
  color: #0f172a;
  font-size: 24px;
  font-weight: 700;
  line-height: 1.3;
}

.empty-guide-main > p {
  max-width: 580px;
  margin: 10px 0 0;
  color: #64748b;
  font-size: 14px;
  line-height: 1.7;
}

.empty-guide-actions {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 10px;
  margin-top: 20px;
}

.empty-guide-actions :deep(.ant-btn-primary) {
  background: #4f46e5;
  border-color: #4f46e5;
}

.empty-admin-hint {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 6px;
  margin-top: 16px;
  color: #64748b;
  font-size: 12px;
}

.empty-admin-hint :deep(.anticon) {
  color: #64748b;
}

.empty-admin-hint :deep(.ant-btn-link) {
  height: auto;
  padding: 0 2px;
  color: #4f46e5;
  font-size: 12px;
}

.empty-guide-steps {
  display: grid;
  align-content: center;
  gap: 0;
  padding: 0 4px;
}

.empty-step {
  min-width: 0;
  display: grid;
  grid-template-columns: 34px minmax(0, 1fr);
  align-items: start;
  gap: 12px;
  padding: 14px 0;
  border-bottom: 1px solid #e2e8f0;
}

.empty-step:last-child {
  border-bottom: 0;
}

.empty-step > span {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 32px;
  height: 32px;
  border-radius: 6px;
  background: #f1f5f9;
  color: #64748b;
  font-size: 11px;
  font-weight: 700;
}

.empty-step.active > span {
  background: #eef2ff;
  color: #4f46e5;
}

.empty-step div {
  min-width: 0;
  display: grid;
  gap: 4px;
}

.empty-step strong {
  color: #1e293b;
  font-size: 14px;
  font-weight: 700;
}

.empty-step em {
  color: #64748b;
  font-size: 12px;
  font-style: normal;
  line-height: 1.55;
}

.empty-guide-flow {
  grid-column: 1 / -1;
  display: grid;
  grid-template-columns: minmax(0, 1fr) 32px minmax(0, 1fr) 32px minmax(0, 1fr);
  align-items: center;
  gap: 12px;
  padding-top: 22px;
  border-top: 1px solid #e2e8f0;
}

.empty-guide-flow div {
  min-width: 0;
  display: grid;
  gap: 3px;
  text-align: center;
}

.empty-guide-flow strong {
  color: #334155;
  font-size: 13px;
}

.empty-guide-flow span {
  color: #94a3b8;
  font-size: 11px;
  line-height: 1.4;
}

.empty-guide-flow i {
  height: 1px;
  background: #cbd5e1;
}

.star-btn {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 28px;
  height: 28px;
  padding: 0;
  border: 0;
  background: transparent;
  color: #94a3b8;
  cursor: pointer;
  font-size: 16px;
  line-height: 1;
  opacity: 0.35;
  transition: color 0.15s, opacity 0.15s, background 0.15s;
}
.project-card:hover .star-btn:not(.starred),
.star-btn:focus-visible {
  opacity: 0.85;
}
.star-btn:hover {
  background: #f8fafc;
  color: #d97706;
  opacity: 1;
}
.star-btn.starred {
  color: #d97706;
  opacity: 1;
}
.star-btn.starred:hover { color: #b45309; }

.project-card-badge {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  height: 22px;
  min-width: 44px;
  padding: 0 8px;
  border-radius: 999px;
  font-size: 12px;
  font-weight: 500;
  line-height: 1;
  white-space: nowrap;
  box-sizing: border-box;
  border: 1px solid #dbe3eb;
  background: #ffffff;
  color: #475569;
}

.project-card-footer {
  min-width: 0;
  min-height: 44px;
  margin-top: auto;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  padding: 7px 10px 9px 18px;
  background: #ffffff;
}

.project-card-meta .project-card-badge {
  flex: 0 0 auto;
}

.action-buttons {
  margin-top: 0;
  flex: 0 0 auto;
  display: flex;
  justify-content: flex-end;
  align-items: center;
  flex-wrap: wrap;
  gap: 2px;
  min-width: 0;
  padding: 0;
  background: #ffffff;
}

.action-buttons :deep(.ant-btn) {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 28px;
  height: 28px;
  color: #475569;
  padding: 0;
  border-radius: 6px;
}
.action-buttons :deep(.ant-btn:hover) {
  background: #f5f7fa;
  color: #111827;
}
.action-buttons :deep(.ant-btn.ant-btn-dangerous) {
  color: #ef4444;
}

.member-permission-modal {
  display: grid;
  gap: 14px;
}

.member-permission-head {
  display: flex;
  justify-content: space-between;
  gap: 12px;
  padding: 12px 14px;
  border: 1px solid #e2e8f0;
  border-radius: 8px;
  background: #f8fafc;
}

.member-permission-head div {
  display: grid;
  gap: 3px;
}

.member-permission-head strong {
  color: #0f172a;
  font-size: 15px;
}

.member-permission-head span {
  color: #64748b;
  font-size: 13px;
}

.member-add-row {
  display: grid;
  grid-template-columns: minmax(0, 1fr) auto;
  gap: 10px;
  align-items: center;
}

.member-user-cell {
  display: flex;
  align-items: center;
  gap: 10px;
}

.member-user-cell strong,
.member-user-cell span {
  display: block;
}

.member-user-cell strong {
  color: #0f172a;
  font-weight: 600;
}

.member-user-cell span {
  color: #94a3b8;
  font-size: 12px;
}

.member-avatar {
  width: 32px;
  height: 32px;
  display: flex;
  align-items: center;
  justify-content: center;
  border-radius: 8px;
  background: #eef2ff;
  color: #4f46e5;
  font-size: 13px;
  font-weight: 700;
}

.member-permission-table :deep(.ant-table-thead > tr > th) {
  background: #f8fafc;
  color: #475569;
  font-size: 12px;
  font-weight: 700;
}

/* 分页 */
.pagination-footer {
  /* 用户 2026-09-30（布局规范）：分页统一 antd a-pagination 并右对齐。 */
  justify-content: flex-end;
  display: flex;
  justify-content: space-between;
  align-items: center;
  margin-top: 12px;
  padding: 14px 20px;
  border: 1px solid #e2e8f0;
  border-radius: 10px;
  background: #ffffff;
  box-shadow: 0 1px 2px rgba(15, 23, 42, 0.03);
}

.page-info {
  font-size: 13px;
  color: #64748b;
}

.page-controls {
  display: flex;
  align-items: center;
  gap: 10px;
}

.page-size-select {
  padding: 5px 10px;
  border: 1px solid #d1d5db;
  border-radius: 6px;
  background: #fff;
  font-size: 13px;
  color: #374151;
  cursor: pointer;
}

.page-btn {
  padding: 5px 14px;
  border: 1px solid #d1d5db;
  border-radius: 6px;
  background: #fff;
  font-size: 13px;
  color: #374151;
  cursor: pointer;
  transition: all 0.15s;
}
.page-btn:hover:not(:disabled) {
  border-color: #4F46E5;
  color: #4F46E5;
}
.page-btn:disabled {
  opacity: 0.5;
  cursor: not-allowed;
  background: #f9fafb;
}

.page-current {
  font-size: 13px;
  font-weight: 700;
  color: #0f172a;
  min-width: 20px;
  text-align: center;
}

/* 响应式 */
@media (min-width: 901px) {
  .project-list-container {
    height: 100%;
    min-height: 0;
    display: flex;
    flex-direction: column;
    overflow: hidden;
  }

  .content-wrapper {
    flex: 1 1 auto;
    min-height: 0;
  }

  .project-card-shell {
    display: flex;
    flex: 1 1 auto;
    flex-direction: column;
    min-height: 0;
  }

  .project-card-grid {
    flex: 1 1 auto;
    min-height: 0;
    overflow-y: auto;
    align-content: start;
  }

  .pagination-footer {
  /* 用户 2026-09-30（布局规范）：分页统一 antd a-pagination 并右对齐。 */
  justify-content: flex-end;
    flex-shrink: 0;
  }
}

@media (max-width: 900px) {
  .project-list-container {
    padding: 16px;
  }
  .welcome-band {
    flex-direction: column;
    align-items: flex-start;
    min-height: 0;
    padding: 16px;
  }
  .welcome-content {
    align-items: flex-start;
  }
  .welcome-band > :deep(.ant-btn-primary) {
    width: 100%;
  }
  .project-summary-panel {
    align-items: stretch;
    flex-direction: column;
  }
  .project-summary-counts {
    flex-wrap: wrap;
  }
  .project-summary-controls {
    width: 100%;
    align-items: stretch;
    flex-direction: column;
  }
  .status-segmented {
    width: 100%;
  }
  .status-segment {
    flex: 1;
  }
  .project-summary-controls :deep(.ant-input-search) {
    width: 100% !important;
  }
  .project-card-grid {
    grid-template-columns: 1fr;
    padding: 0;
  }
  .first-project-state {
    grid-template-columns: 1fr;
    padding: 22px;
  }
  .empty-guide-main {
    padding: 0;
  }
  .empty-guide-flow {
    grid-template-columns: 1fr;
    gap: 10px;
  }
  .empty-guide-flow i {
    width: 1px;
    height: 18px;
    margin: 0 auto;
  }
}

@media (max-width: 560px) {
  .welcome-content {
    flex-direction: column;
    gap: 8px;
  }
  .welcome-copy h1 {
    font-size: 18px;
  }
  .project-summary-counts {
    display: grid;
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
  .summary-count-item {
    min-width: 0;
  }
  .first-project-state {
    padding: 18px;
  }
  .empty-guide-main h2 {
    font-size: 21px;
  }
}

.header-actions {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-shrink: 0;
}
</style>

<style scoped>
/* 用户 2026-09-30：项目管理页**从矩阵卡片改为横向列表**，配套新的页头（标题一行、计数+筛选+动作一行）。
   用 .project-card-shell 前缀提高特异性，直接盖住原来的矩阵样式，避免去改老规则的细节。 */
.project-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  flex-wrap: wrap;
  padding: 14px 4px 10px;
}
.project-page-title { margin: 0; font-size: 17px; font-weight: 650; color: #0f172a; }
.project-header-right { display: flex; align-items: center; gap: 12px; flex-wrap: wrap; }
.project-summary-counts--inline { display: flex; align-items: center; gap: 14px; }
/* 列表：一列铺满（原来是多列矩阵），行间距收紧 */
.project-card-shell .project-card-grid {
  display: flex;
  flex-direction: column;
  gap: 8px;
  grid-template-columns: none;
}
/* 每一行：标题/描述在左，本体状态与操作按钮在右，整行可点。
   注意：老矩阵样式给 .project-card 设了 `flex-direction: column` + 固定高度 + `overflow: hidden`
   （实测行高被压到 40px 而内容 166px，项目名被纵向裁切）—— 这里三项必须一起覆盖。 */
.project-card-shell .project-card {
  display: flex;
  flex-direction: row;
  align-items: center;
  gap: 14px;
  /* 关键：列表容器是 flex column，卡片默认会被压缩（实测 12 行被压到 40.28px = 受限高度均分），
     内容 86px 撑破 40px 的盒子就出现"项目名纵向被裁/上浮重叠"。这里禁止收缩，按内容取高、超出由外层滚动。 */
  flex: 0 0 auto;
  height: auto;
  min-height: 0;
  overflow: visible;
  padding: 10px 12px;
}
.project-card-shell .project-card-header { flex: 1 1 auto; min-width: 0; }
/* 标题块保持"名称 / 编号 / 描述 / 创建者"纵向堆叠（老样式是 grid，行内改 flex 更稳） */
.project-card-shell .project-card-title { display: flex; flex-direction: column; gap: 2px; min-width: 0; }
.project-card-shell .project-card-footer {
  flex: 0 0 auto;
  margin: 0;
  padding: 0;
  border: 0;
  background: transparent;
}
/* 骨架屏也按列表行来：矩阵时代的三个统计占位条不再需要 */
.project-card-shell .skeleton-card-stats { display: none; }
.project-card-shell .project-card-skeleton { display: flex; align-items: center; gap: 14px; padding: 10px 12px; }
</style>

<style scoped>
/* 用户 2026-09-30：①状态 TAB 上带数量（替代单独那块 项目总数/已归档）；
   ②修掉"第一页偏窄、翻页后才正常"——本页容器原来是 `flex: 0 1 auto` + max-width，
   右栏内容区是 flex 行，首帧不拉伸会偏窄，交互重排后才恢复；这里显式占满主轴并允许收缩。 */
.status-segment-count {
  margin-left: 5px;
  font-size: 11px;
  font-weight: 500;
  color: #94a3b8;
}
.status-segment.active .status-segment-count { color: #4f46e5; }
.project-list-container {
  flex: 1 1 auto;
  width: 100%;
  min-width: 0;
  max-width: none;
  display: flex;
  flex-direction: column;
  overflow-x: hidden;
}
.project-list-container .content-wrapper {
  flex: 1 1 auto;
  min-width: 0;
  width: 100%;
}
</style>


<style scoped>
/* 用户 2026-09-30：①状态 TAB 作为**页面顶部标签条**（对齐知识资产 / 资料库）；
   ②列表行**压到单行紧凑**（原来标题块纵向堆叠 名称/编号/创建者，行高到 108px）。 */
.pm-status-strip {
  flex: 0 0 auto;
  display: flex;
  align-items: center;
  padding: 4px 4px 10px;
  border-bottom: 1px solid #eef2f7;
  margin-bottom: 8px;
}
/* 顶部条里的分段控件沿用平台样式（无需再改），只把间距收紧一点 */
.pm-status-strip .status-segmented { gap: 2px; }

/* 行：单行布局 —— 标题块改为横向排列（名称 · #编号 · 创建者·时间 · 描述），整体一行 */
.project-card-shell .project-card {
  padding: 7px 12px;
  gap: 10px;
}
.project-card-shell .project-card-title {
  display: flex;
  flex-direction: row;
  align-items: baseline;
  gap: 8px;
  min-width: 0;
  flex-wrap: nowrap;
  overflow: hidden;
}
.project-card-shell .project-card-title strong {
  flex: 0 0 auto;
  font-size: 13px;
}
.project-card-shell .project-card-id,
.project-card-shell .project-card-owner { flex: 0 0 auto; font-size: 11px; }
/* 描述可长可短：占用剩余空间，超出省略（不再换行撑高行） */
.project-card-shell .project-card-title > span {
  flex: 1 1 auto;
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  font-size: 12px;
  color: #94a3b8;
}
.project-card-shell .project-card-footer { gap: 8px; }
.project-card-shell .project-card-meta { font-size: 11px; white-space: nowrap; }
.project-card-shell .action-buttons { flex: 0 0 auto; }
</style>

<style scoped>
/* 用户 2026-09-30：行**再压一层** —— 实测 cardH 70px 的原因是两个内部块各自多行：
   .project-card-header 老样式是 `display: grid`（标题块与星标/归档标签竖排 = 54px）、
   .project-card-footer 里的元信息会换行（44px）。这里把两者都改成**单行 flex**。 */
.project-card-shell .project-card-header {
  display: flex;
  flex-direction: row;
  align-items: center;
  gap: 8px;
  min-width: 0;
}
.project-card-shell .project-card-header .project-card-header-actions {
  flex: 0 0 auto;
  display: inline-flex;
  align-items: center;
  gap: 6px;
}
.project-card-shell .project-card-footer {
  display: flex;
  flex-direction: row;
  align-items: center;
  flex-wrap: nowrap;
  gap: 10px;
  min-width: 0;
}
.project-card-shell .project-card {
  padding: 6px 12px;
}
.project-card-shell .project-card-title strong { line-height: 20px; }
</style>

<style scoped>
/* 用户 2026-09-30：上一版覆盖**没生效**（实测 headerH 仍 54px、footerH 仍 44px）——
   说明老规则特异性更高。这里用 !important 明确压过去，把行压成**真正的单行**。 */
.project-card-shell .project-card-header {
  display: flex !important;
  flex-direction: row !important;
  align-items: center !important;
  grid-template-rows: none !important;
  gap: 8px !important;
  height: auto !important;
  min-height: 0 !important;
  padding: 0 !important;
}
.project-card-shell .project-card-title {
  display: flex !important;
  flex-direction: row !important;
  flex-wrap: nowrap !important;
  align-items: baseline !important;
  gap: 8px !important;
  height: auto !important;
  min-height: 0 !important;
  padding: 0 !important;
}
.project-card-shell .project-card-footer {
  display: flex !important;
  flex-direction: row !important;
  flex-wrap: nowrap !important;
  align-items: center !important;
  height: auto !important;
  min-height: 0 !important;
  padding: 0 !important;
  margin: 0 !important;
  border: 0 !important;
}
/* 用户 2026-09-30：**这一条是"最后生效"的行内边距**（带 !important + 更高特异性，先前是 6px 12px）。
   原来把项目行压成 42px 的密集表格感；列表行重排后需要 12px 14px 的呼吸感，因此在这里（而不是另加一条）改。 */
.project-card-shell .project-card { padding: 12px 14px !important; gap: 12px !important; align-items: flex-start !important; }
</style>

<style scoped>
/* 用户 2026-09-30（项目管理页微调）：
   ① 状态 TAB **居中**；
   ② 页头单行 —— 搜索框在左、操作按钮在右（不再单独占一行，标题「项目管理」已去掉）；
   ③ 编号写作「#267」后的字形对齐。 */
.pm-status-strip {
  display: flex;
  justify-content: center;
  /* 用户 2026-09-30（布局规范 §2）：TAB 距页面顶部应为 ≈14px。
     前面那条 .pm-status-strip 还带着 `padding: 4px 4px 10px`（顶部 4px 会让控件落到 18px），
     这里（最后生效的一条）把**上**内边距归零、保留 10px 下间距 → 控件正好落在页面留白 14px 处。 */
  padding: 0 0 10px;
}
.status-segmented {
  margin: 0 auto;
}
.project-header {
  display: flex;
  align-items: center;
  gap: 12px;
}
.project-header .header-search {
  width: 240px;
  flex: 0 0 auto;
}
.project-header .header-actions {
  margin-left: auto;
  display: flex;
  align-items: center;
  gap: 8px;
}
.project-card-id {
  font-variant-numeric: tabular-nums;
  letter-spacing: .01em;
}
</style>




<style scoped>
/* 用户 2026-09-30：**项目管理列表行重排**。
   实测原状：行高 42px、padding 6/12，项目名 + #id + 创建人 + 收藏 + 创建时间 + 4 个图标全挤在一行 →
   像密集表格行而不像项目列表。现在改为三栏：首字方块 | 名称+元信息+描述 | 收藏与操作。 */
.project-card-grid {
  display: flex;
  flex-direction: column;
  gap: 8px;
}
.project-card {
  display: flex;
  align-items: flex-start;
  gap: 12px;
  padding: 12px 14px;
  background: #fff;
  border: 1px solid #e8eef5;
  border-radius: 10px;
  transition: border-color .14s ease, background-color .14s ease;
}
.project-card:hover {
  background: #f8fafc;
  border-color: #cbd5e1;
}
/* 左侧首字方块：给每行一个视觉锚点（不用任何竖条装饰）。 */
.project-card-avatar {
  flex: 0 0 auto;
  width: 34px;
  height: 34px;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  border-radius: 10px;
  background: #eef2ff;
  color: #4f46e5;
  font-size: 15px;
  font-weight: 600;
  line-height: 1;
}
.project-card-main {
  flex: 1 1 auto;
  min-width: 0;
  display: flex;
  flex-direction: column;
  gap: 4px;
}
.project-card-line1 {
  display: flex;
  align-items: center;
  gap: 8px;
  min-width: 0;
}
.project-card-name {
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  font-size: 13.5px;
  font-weight: 600;
  color: #0f172a;
}
.project-card-model-counts {
  display: inline-flex;
  flex: 0 0 auto;
  gap: 4px;
  white-space: nowrap;
}
.project-card-model-counts > span {
  padding: 1px 6px;
  border-radius: 6px;
  background: #eef2f7;
  color: #475569;
  font-size: 12px;
  font-variant-numeric: tabular-nums;
}
/* 用户 2026-10-20：后台任务（迁移包导入后的规则编译）进行中，名称旁转圈。 */
.project-card-task-spin {
  flex: 0 0 auto;
  display: inline-grid;
  place-items: center;
  color: #6366f1;
  font-size: 13px;
}
.project-card-line2 {
  display: flex;
  align-items: center;
  gap: 8px;
  min-width: 0;
  overflow: hidden;
  font-size: 12px;
  color: #94a3b8;
  white-space: nowrap;
}
.project-card-line2 > span,
.project-card-line2 > small {
  overflow: hidden;
  text-overflow: ellipsis;
}
/* 元信息之间用**小圆点**分隔（遵守"禁止左侧竖条"，用间隔符而不是竖线）。 */
.project-card-line2 > * + *::before {
  content: '·';
  margin-right: 6px;
  color: #cbd5e1;
}
.project-card-id {
  font-variant-numeric: tabular-nums;
  color: #a3b0c2;
}
.project-card-desc {
  margin: 0;
  font-size: 12px;
  color: #64748b;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.project-card-actions {
  flex: 0 0 auto;
  display: flex;
  align-items: center;
  gap: 2px;
}
.project-card-actions .star-btn { color: #cbd5e1; }
.project-card-actions .star-btn.starred { color: #f59e0b; }
.project-card-actions .action-buttons { display: flex; align-items: center; }
.project-card-actions :deep(.ant-btn) { color: #94a3b8; }
.project-card-actions :deep(.ant-btn:hover) {
  color: #4f46e5;
  background: #eef2ff;
}
</style>

<style scoped>
/* 用户 2026-09-30：**骨架屏与最新列表行对齐**。
   真实行 = 12px 14px 内边距 + 10px 圆角 + 1px #e8eef5 边框；
           左 34px 首字方块；中「名称行 + 元信息行」；右操作位。
   骨架屏逐项复用同一套尺寸，避免加载完成时布局跳动。 */
.project-card--skeleton {
  /* 复用 .project-card 的边框/圆角/内边距（注意：行内边距那条 !important 规则也覆盖这里，正是想要的） */
  cursor: default;
  pointer-events: none;
}
.skeleton-avatar {
  flex: 0 0 auto;
  width: 34px;
  height: 34px;
  border-radius: 10px;
  background: #eef2f7;
  position: relative;
  overflow: hidden;
}
.skeleton-avatar::after,
.skeleton-line::after {
  content: '';
  position: absolute;
  inset: 0;
  background: linear-gradient(90deg, rgba(255, 255, 255, 0) 0%, rgba(255, 255, 255, .75) 50%, rgba(255, 255, 255, 0) 100%);
  animation: pm-skeleton-shimmer 1.35s ease-in-out infinite;
  transform: translateX(-100%);
}
.skeleton-main {
  flex: 1 1 auto;
  min-width: 0;
  display: flex;
  flex-direction: column;
  /* 高度贴近真实行：实测真实行 71px，骨架 8px 间距 + 11px 描述行会到 78px，这里收到 6/9。 */
  gap: 6px;
  padding-top: 1px;
}
.skeleton-actions {
  flex: 0 0 auto;
  display: flex;
  align-items: center;
  padding-top: 4px;
}
.skeleton-line {
  position: relative;
  overflow: hidden;
  height: 11px;
  border-radius: 6px;
  background: #eef2f7;
}
/* 名称行 ≈ 名称长度；元信息行更长；操作位 ≈ 收藏 + 4 个图标的宽度 */
.skeleton-line--title { width: 42%; height: 13px; }
.skeleton-line--meta { width: 68%; }
.skeleton-line--desc { width: 52%; height: 9px; }
.skeleton-line--action { width: 132px; }
@keyframes pm-skeleton-shimmer {
  100% { transform: translateX(100%); }
}
@media (prefers-reduced-motion: reduce) {
  .skeleton-avatar::after,
  .skeleton-line::after { animation: none; }
}
</style>



<style scoped>
/* 2026-10-19：零项目空态重做（用户："这样的空页面很奇怪"）。
   原版是"大描边卡片 + 左右两栏 + 编号步骤 + 流程条"，嵌在右栏时显得又空又重。
   新版只用留白与居中的一组元素表达：柔和标记 → 标题 → 一句话 → 两个动作 → 一行流程注脚。
   禁止左侧竖条；强调只靠图标、圆角、底色与字重。 */
.first-project-state {
  display: grid;
  /* 必须显式覆盖旧版的左右两栏 grid（minmax(0,1.15fr) minmax(280px,.85fr)）：
     否则欢迎卡会被塞进左列，看着就是"没有水平居中"（2026-10-20 用户真机）。 */
  grid-template-columns: minmax(0, 1fr);
  gap: 0;
  place-items: center;
  min-height: calc(100vh - 150px);
  padding: 32px 0 56px;
  /* 旧版这块是"大描边卡片"，新版只用留白，不再保留边框/底色/圆角/阴影。 */
  border: 0;
  border-radius: 0;
  background: transparent;
  box-shadow: none;
}
.first-project-inner {
  width: 100%;
  max-width: 540px;
  display: grid;
  justify-items: center;
  gap: 12px;
  text-align: center;
}
.first-project-mark {
  position: relative;
  width: 60px;
  height: 60px;
  margin-bottom: 2px;
  display: grid;
  place-items: center;
  border-radius: 19px;
  color: #4f46e5;
  font-size: 26px;
  background: linear-gradient(145deg, #f7f5ff 0%, #eef2ff 60%, #e3e9ff 100%);
  box-shadow: inset 0 0 0 1px rgba(99, 102, 241, .12), 0 14px 30px rgba(79, 70, 229, .10);
}
.first-project-mark::after {
  content: '';
  position: absolute;
  inset: -9px;
  border-radius: 26px;
  border: 1px solid rgba(99, 102, 241, .07);
}
.first-project-inner h2 {
  margin: 6px 0 0;
  color: #0f172a;
  font-size: 22px;
  font-weight: 700;
  line-height: 1.35;
  letter-spacing: .01em;
}
.first-project-inner > p {
  max-width: 430px;
  margin: 0;
  color: #64748b;
  font-size: 13px;
  line-height: 1.75;
}
.first-project-actions {
  display: flex;
  flex-wrap: wrap;
  justify-content: center;
  gap: 10px;
  margin-top: 8px;
}
.first-project-actions :deep(.ant-btn) {
  height: 38px;
  padding: 0 18px;
  border-radius: 10px;
  font-size: 13px;
}
.first-project-actions :deep(.ant-btn-primary) {
  border-color: #4f46e5;
  background: #4f46e5;
  box-shadow: 0 8px 18px rgba(79, 70, 229, .20);
}
.first-project-actions :deep(.ant-btn-primary:hover) {
  border-color: #4338ca;
  background: #4338ca;
}
.first-project-actions :deep(.ant-btn-default) {
  border-color: #e2e8f0;
  color: #475569;
}
.first-project-actions :deep(.ant-btn-default:hover) {
  border-color: #c7d2fe;
  color: #4338ca;
}
.first-project-flow {
  display: flex;
  align-items: center;
  gap: 12px;
  margin-top: 18px;
  color: #94a3b8;
  font-size: 11.5px;
  line-height: 1.2;
}
.first-project-flow i {
  width: 20px;
  height: 1px;
  background: #e2e8f0;
}
.first-project-state .empty-admin-hint {
  justify-content: center;
  margin-top: 12px;
}
@media (max-width: 900px) {
  .first-project-state {
    min-height: 0;
    padding: 40px 0 32px;
  }
  .first-project-inner h2 { font-size: 20px; }
}
</style>

<script setup>
import { computed, onMounted, reactive, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { message, Modal } from 'ant-design-vue'
import { CheckCircleFilled, CopyOutlined } from '@ant-design/icons-vue'
import { useAuthzStore } from '@/stores/authz'
import { useProjectStore } from '@/stores/project'
import api from '@/api'
import { formatAppDateTime } from '@/utils/time.js'
import SystemOrgPanel from '@/components/system-settings/SystemOrgPanel.vue'
import SystemLLMPanel from '@/components/system-settings/SystemLLMPanel.vue'

import SystemAuditPanel from '@/components/system-settings/SystemAuditPanel.vue'
import SystemLogPanel from '@/components/system-settings/SystemLogPanel.vue'
import SystemLicensePanel from '@/components/system-settings/SystemLicensePanel.vue'
import SystemPluginPanel from '@/components/system-settings/SystemPluginPanel.vue'
import SystemOntologyIntegrationPanel from '@/components/system-settings/SystemOntologyIntegrationPanel.vue'
import SystemPerformancePanel from '@/components/system-settings/SystemPerformancePanel.vue'

import MemberFormModal from '@/components/system-settings/modals/MemberFormModal.vue'
import DepartmentFormModal from '@/components/system-settings/modals/DepartmentFormModal.vue'
import RoleFormModal from '@/components/system-settings/modals/RoleFormModal.vue'
import { t } from '@/i18n'

const authzStore = useAuthzStore()
const projectStore = useProjectStore()
const route = useRoute()
const router = useRouter()
const activeTab = ref('org')
/**
 * 用户 2026-09-30：平台管理层下沉 —— 本页的各个分区现在分别作为**项目右栏标签**出现
 * （组织与权限 / 审计管理 / 插件管理 / 参数配置 / 集成密钥 / 产品授权）。
 * 传 `only-section`（如 'org'）时：隐藏左侧配置项导航，只显示该分区；不传时保持原整页行为。
 */
const props = defineProps({ onlySection: { type: String, default: '' } })
if (props.onlySection) activeTab.value = props.onlySection
if (fusionShell && activeTab.value === 'llm') activeTab.value = 'org'
const settingsTabKeys = new Set(['org', 'llm', 'notifications', 'audit', 'logs', 'plugins', 'integrations', 'performance'])
const pluginEntries = ref([])

const rbacTab = ref('users')
const selectedRole = ref(null)
const selectedDeptId = ref(null)
const memberSearchText = ref('')
const deptMemberSearchText = ref('')

const currentPage = ref(1)
const pageSize = 10

// Loading states
const loadingUsers = ref(false)
const loadingDepartments = ref(false)
const loadingRoles = ref(false)
const loadingAuditLogs = ref(false)
const loadingMatrix = ref(false)


const userRoleFilter = ref(null)
const userStatusFilter = ref(null)
const isSystemSuperuser = computed(() => Boolean(authzStore.currentUser?.is_superuser))
const canManageUsers = computed(() => isSystemSuperuser.value || authzStore.hasSystemPermission('system.user.manage'))
// 用户 2026-10-10：解锁是**独立权限点**（安全管理员 + 系统管理员），与"管理用户"分开判 ——
// 配"登录失败锁定"策略的人必须能解锁，但不该因此拿到增删改用户的能力（三员互不越权）。
const canUnlockUsers = computed(() => isSystemSuperuser.value || authzStore.hasSystemPermission('system.user.unlock'))
const canManageRoles = computed(() => isSystemSuperuser.value || authzStore.hasSystemPermission('role.manage'))
const canManageDepartments = computed(() => isSystemSuperuser.value || authzStore.hasSystemPermission('department.manage'))
// 融合部署：授权由平台负责，界面不再出现「产品授权」。
const fusionShell = import.meta.env.VITE_DATAGOV_SHELL === 'ontoplato'
const hasLicensePlugin = computed(() => !fusionShell && pluginEntries.value.some(entry => (
  entry.type === 'system_settings_tab'
  && entry.key === 'license'
  && entry.component === 'SystemLicensePanel'
)))

// ---------------- 组织与部门状态 ----------------
const showDeptModal = ref(false)
const isEditDept = ref(false)
const deptForm = reactive({
  id: null,
  name: '',
  code: '',
  parent_id: null,
  leader_user_id: null,
  description: '',
  sort_order: 0
})

// 组织树数据（从 API 加载）
const deptTree = ref([])

// 扁平化部门列表（用于表单选择）
const deptList = ref([])
const deptUserList = ref([])
const deptUserTotal = ref(0)
const loadingDeptUsers = ref(false)
// ---------------- 预留选择状态 ----------------
const selectedUserForBindings = ref(null)
const selectedUserRoleBindings = ref([])
const userRoleBindingForm = reactive({
  role_id: null,
  scope_id: null,
  granted_reason: 'system_settings_manual_bind',
})

async function fetchDepartments() {
  loadingDepartments.value = true
  try {
    const tree = await api.departments.getTree()
    deptTree.value = tree || []
    const list = await api.departments.list()
    deptList.value = list || []
    if (!selectedDeptId.value && deptTree.value.length) {
      selectedDeptId.value = deptTree.value[0].id
    }
  } catch (e) {
    console.error('Failed to fetch departments', e)
  } finally {
    loadingDepartments.value = false
  }
}

function ensureSystemPermission(allowed, deniedMessage) {
  if (allowed) return true
  message.warning(deniedMessage)
  return false
}

function openAddDeptModal() {
  if (!ensureSystemPermission(canManageDepartments.value, t('当前账号缺少“管理部门”权限，暂不可新增部门'))) return
  isEditDept.value = false
  deptForm.id = null
  deptForm.name = ''
  deptForm.code = ''
  deptForm.parent_id = selectedDeptId.value
  deptForm.leader_user_id = null
  deptForm.description = ''
  deptForm.sort_order = 0
  showDeptModal.value = true
}

function openEditDeptModal(dept) {
  if (!ensureSystemPermission(canManageDepartments.value, t('当前账号缺少“管理部门”权限，暂不可编辑部门'))) return
  const targetDept = typeof dept === 'number' ? findDeptNode(deptTree.value, dept) : dept
  if (!targetDept) return
  isEditDept.value = true
  deptForm.id = targetDept.id
  deptForm.name = targetDept.name
  deptForm.code = targetDept.code
  deptForm.parent_id = targetDept.parent_id
  deptForm.leader_user_id = targetDept.leader_user_id
  deptForm.description = targetDept.description || ''
  deptForm.sort_order = targetDept.sort_order || 0
  showDeptModal.value = true
}

function getSelectedDeptParent() {
  const node = findDeptNode(deptTree.value, selectedDeptId.value)
  if (!node || !node.parent_id) return t('无')
  const parent = findDeptNode(deptTree.value, node.parent_id)
  return parent ? parent.name : t('无')
}

function findDeptNode(nodes, id) {
  for (const n of nodes) {
    if (n.id === id) return n
    if (n.children?.length) {
      const found = findDeptNode(n.children, id)
      if (found) return found
    }
  }
  return null
}

async function submitDept() {
  if (!ensureSystemPermission(canManageDepartments.value, t('当前账号缺少“管理部门”权限，暂不可保存部门'))) return
  if (!deptForm.name.trim()) {
    message.warning(t('请输入名称'))
    return
  }
  try {
    const payload = {
      name: deptForm.name.trim(),
      code: deptForm.code?.trim() || undefined,
      parent_id: deptForm.parent_id ?? null,
      leader_user_id: deptForm.leader_user_id ?? null,
      description: deptForm.description?.trim() || null,
      sort_order: Number(deptForm.sort_order || 0),
    }
    if (isEditDept.value) {
      await api.departments.update(deptForm.id, payload)
      message.success(t('部门修改成功'))
    } else {
      await api.departments.create(payload)
      message.success(t('部门创建成功'))
    }
    showDeptModal.value = false
    await fetchDepartments()
    if (selectedDeptId.value) {
      await fetchDepartmentUsers()
    }
  } catch (e) {
    const detail = e?.response?.data?.detail || e?.message || (isEditDept.value ? t('修改失败') : t('创建失败'))
    message.error(String(detail))
  }
}

async function deleteDept(deptId) {
  if (!ensureSystemPermission(canManageDepartments.value, t('当前账号缺少“管理部门”权限，暂不可删除部门'))) return
  Modal.confirm({
    title: t('确认删除'),
    content: t('确定要删除此部门吗？删除后该部门下的子部门需要重新分配。'),
    okText: t('确定'),
    cancelText: t('取消'),
    async onOk() {
      try {
        await api.departments.delete(deptId)
        message.success(t('删除成功'))
        if (selectedDeptId.value === deptId) {
          selectedDeptId.value = null
          deptUserList.value = []
          deptUserTotal.value = 0
        }
        await fetchDepartments()
      } catch (e) {
        message.error(e?.response?.data?.detail || e?.message || t('删除失败'))
      }
    }
  })
}

function getDeptTreeData(nodes = []) {
  return (nodes || []).map(node => ({
    ...node,
    key: node.id,
    title: node.name,
    children: getDeptTreeData(node.children || []),
  }))
}

// 组织树搜索
const deptSearchText = ref('')
const filteredDeptTree = computed(() => {
  if (!deptSearchText.value) return getDeptTreeData(deptTree.value)
  const s = deptSearchText.value.toLowerCase()
  const filterNode = (nodes) => {
    return (nodes || []).reduce((acc, node) => {
      const match = node.name.toLowerCase().includes(s)
      const children = filterNode(node.children || [])
      if (match || children.length > 0) {
        acc.push({
          ...node,
          key: node.id,
          title: node.name,
          children,
        })
      }
      return acc
    }, [])
  }
  return filterNode(deptTree.value)
})

const expandedDeptKeys = computed(() => {
  const keys = []
  const walk = (nodes) => {
    for (const node of nodes || []) {
      keys.push(node.key)
      if (node.children?.length) {
        walk(node.children)
      }
    }
  }
  walk(filteredDeptTree.value)
  return keys
})

const currentDeptNode = computed(() => findDeptNode(deptTree.value, selectedDeptId.value))
const selectedDeptKeys = computed(() => selectedDeptId.value ? [selectedDeptId.value] : [])

function handleDeptSelect(keys) {
  selectedDeptId.value = Array.isArray(keys) && keys.length ? Number(keys[0]) : null
}

const deptMemberKeyword = computed(() => deptMemberSearchText.value.trim())

async function fetchDepartmentUsers() {
  if (!selectedDeptId.value) {
    deptUserList.value = []
    deptUserTotal.value = 0
    return
  }
  loadingDeptUsers.value = true
  try {
    const params = {
      page: 1,
      page_size: 100,
      department_id: selectedDeptId.value,
      keyword: deptMemberKeyword.value || undefined,
    }
    const [rows, total] = await Promise.all([
      api.users.list(params),
      api.users.count({
        department_id: selectedDeptId.value,
        keyword: params.keyword,
      }),
    ])
    deptUserList.value = rows || []
    deptUserTotal.value = Number(total?.total || 0)
  } catch (e) {
    console.error('Failed to fetch department users', e)
    deptUserList.value = []
    deptUserTotal.value = 0
  } finally {
    loadingDeptUsers.value = false
  }
}

// 用户列表
const userList = ref([])
const userQueryTotal = ref(0)

async function fetchUsers() {
  loadingUsers.value = true
  try {
    // 用户 2026-10-10：**状态筛选真的传给后端了**（原来只传 page/page_size/keyword ——
    // 那个"全部状态"下拉选完还是同一页数据，等于假筛选，"找不到被锁定的用户"就是这么来的）。
    // 支持按账号状态筛（active / disabled / locked），服务端过滤 + 服务端计数。
    const statusFilter = userStatusFilter.value || undefined
    const params = {
      page: currentPage.value,
      page_size: pageSize,
      keyword: memberSearchText.value || undefined,
      status: statusFilter,
    }
    const [res, total] = await Promise.all([
      api.users.list(params),
      api.users.count({
        keyword: params.keyword,
        status: statusFilter,
      }).then(res => Number(res?.total || 0))
    ])
    userList.value = res || []
    userQueryTotal.value = total
  } catch (e) {
    console.error('Failed to fetch users', e)
    userList.value = []
    userQueryTotal.value = 0
  } finally {
    loadingUsers.value = false
  }
}

const filteredUsers = computed(() => {
  return userList.value || []
})

const totalFiltered = computed(() => userQueryTotal.value)
const pageStart = computed(() => (totalFiltered.value || 0) === 0 ? 0 : (currentPage.value - 1) * pageSize + 1)
const paginatedUsers = computed(() => filteredUsers.value)
const pageEnd = computed(() => {
  if ((totalFiltered.value || 0) === 0 || paginatedUsers.value.length === 0) return 0
  return Math.min(pageStart.value + paginatedUsers.value.length - 1, totalFiltered.value)
})

// ---------------- 成员管理状态 ----------------
const showAddMemberModal = ref(false)
const isEditMember = ref(false)
const memberForm = reactive({
  id: null,
  username: '',
  email: '',
  full_name: '',
  password: '',
  status: 'pending_initial_password',
  must_change_password: true,
  department_id: null,
  is_active: true,
  is_superuser: false,
  role_ids: []
})
const passwordResetResultOpen = ref(false)
const passwordResetResult = reactive({
  userName: '',
  temporary_password: '',
})

async function openAddMemberModal() {
  if (!ensureSystemPermission(canManageUsers.value, t('当前账号缺少"管理用户"权限，暂不可新增用户'))) return
  
  // 确保部门和角色数据已加载
  if (deptList.value.length === 0) {
    await fetchDepartments()
  }
  if (roleList.value.length === 0) {
    await fetchRoles()
  }
  
  isEditMember.value = false
  memberForm.id = null
  memberForm.username = ''
  memberForm.email = ''
  memberForm.full_name = ''
  memberForm.password = ''
  memberForm.status = 'pending_initial_password'
  memberForm.must_change_password = true
  memberForm.department_id = null
  memberForm.is_active = true
  memberForm.is_superuser = false
  memberForm.role_ids = []
  showAddMemberModal.value = true
}

async function editMember(user) {
  if (!ensureSystemPermission(canManageUsers.value, t('当前账号缺少“管理用户”权限，暂不可编辑用户'))) return
  isEditMember.value = true
  memberForm.id = user.id
  memberForm.username = user.username
  memberForm.email = user.email
  memberForm.full_name = user.full_name || ''
  memberForm.password = ''
  memberForm.status = user.status || (user.is_active ? 'active' : 'disabled')
  memberForm.must_change_password = user.must_change_password ?? false
  memberForm.department_id = user.department_id ?? null
  memberForm.is_active = user.is_active
  memberForm.is_superuser = user.is_superuser
  showAddMemberModal.value = true
}

async function removeMember(user) {
  if (!ensureSystemPermission(canManageUsers.value, t('当前账号缺少“管理用户”权限，暂不可删除用户'))) return
  Modal.confirm({
    title: t('确认移除'),
    content: t('确定要删除用户 [{0}] 吗？', [user.full_name || user.username]),
    okText: t('确定'),
    cancelText: t('取消'),
    async onOk() {
      try {
        await api.users.delete(user.id)
        message.success(t('删除成功'))
        await fetchUsers()
      } catch (e) {
        message.error(t('删除失败'))
      }
    }
  })
}

function resetUserPassword(user) {
  if (!ensureSystemPermission(canManageUsers.value, t('当前账号缺少“管理用户”权限，暂不可重置密码'))) return
  if (Number(user.id) === Number(authzStore.currentUser?.id)) {
    message.info(t('请前往个人中心修改自己的密码'))
    return
  }
  const userName = user.full_name || user.username
  Modal.confirm({
    title: t('确认重置密码'),
    content: t('将为“{0}”生成新的临时密码，并立即使该用户原有登录状态失效。', [userName]),
    okText: t('确认重置'),
    cancelText: t('取消'),
    async onOk() {
      try {
        const result = await api.users.resetPassword(user.id)
        passwordResetResult.userName = userName
        passwordResetResult.temporary_password = result?.temporary_password || ''
        passwordResetResultOpen.value = true
        await fetchUsers()
      } catch (error) {
        console.error('Reset user password failed:', error)
        throw error
      }
    },
  })
}

async function copyTemporaryPassword() {
  const password = passwordResetResult.temporary_password
  if (!password) return
  try {
    if (navigator.clipboard?.writeText) {
      await navigator.clipboard.writeText(password)
    } else {
      const input = document.createElement('textarea')
      input.value = password
      input.style.position = 'fixed'
      input.style.opacity = '0'
      document.body.appendChild(input)
      input.select()
      document.execCommand('copy')
      document.body.removeChild(input)
    }
    message.success(t('临时密码已复制'))
  } catch {
    message.error(t('复制失败，请手动选择密码复制'))
  }
}

function clearPasswordResetResult() {
  passwordResetResult.userName = ''
  passwordResetResult.temporary_password = ''
}

async function submitMember() {
  if (!ensureSystemPermission(canManageUsers.value, t('当前账号缺少“管理用户”权限，暂不可保存用户'))) return
  const username = memberForm.username.trim()
  const email = String(memberForm.email || '').trim()
  const usernamePattern = /^[A-Za-z0-9_.-]{3,100}$/
  const emailPattern = /^[^\s@]+@[^\s@]+\.[^\s@]+$/
  if (!username) {
    message.warning(t('请填写用户名'))
    return
  }
  if (!usernamePattern.test(username)) {
    message.warning(t('用户名至少 3 位，只能包含字母、数字、下划线、横线或点'))
    return
  }
  if (email && !emailPattern.test(email)) {
    message.warning(t('请输入正确的邮箱格式'))
    return
  }
  if (!isEditMember.value && !memberForm.password) {
    message.warning(t('请填写密码'))
    return
  }
  try {
    const payload = { ...memberForm, username, email: email || null }
    if (!payload.password) delete payload.password
    payload.is_active = payload.status !== 'disabled'
    if (isEditMember.value) {
      await api.users.update(memberForm.id, payload)
      message.success(t('用户修改成功'))
    } else {
      await api.users.create(payload)
      message.success(t('用户创建成功'))
    }
    showAddMemberModal.value = false
    await fetchUsers()
  } catch (e) {
    // 错误已由 request.ts 拦截器显示，这里不再重复提示
    console.error('Submit member failed:', e)
  }
}

async function toggleUserActive(user) {
  if (!ensureSystemPermission(canManageUsers.value, t('当前账号缺少“管理用户”权限，暂不可变更用户状态'))) return
  try {
    if (user.is_active) {
      await api.users.deactivate(user.id)
    } else {
      await api.users.activate(user.id)
    }
    message.success(user.is_active ? t('用户已停用') : t('用户已激活'))
    await fetchUsers()
  } catch (e) {
    message.error(t('操作失败'))
  }
}

/**
 * 解锁被锁定的账号（用户 2026-10-10）。
 *
 * 只清登录失败计数与锁定截止时间：**不动密码、不踢会话、不强制改密** —— 这三件事是「重置密码」的副作用，
 * 拿它当解锁用代价过大。权限点 `system.user.unlock`（安全管理员 + 系统管理员）。
 */
async function unlockUser(user) {
  if (!ensureSystemPermission(canUnlockUsers.value, t('当前账号缺少“解锁用户账号”权限，暂不可解锁'))) return
  try {
    await api.users.unlock(user.id)
    message.success(t('{0} 已解锁，可以重新登录', [user.full_name || user.username]))
    await fetchUsers()
  } catch (e) {
    message.error(t('解锁失败'))
  }
}

// 角色列表（从 API 加载）
const roleList = ref([])

async function fetchRoles() {
  loadingRoles.value = true
  try {
    roleList.value = await api.rbac.listRoles()
  } catch (e) {
    console.error('Failed to fetch roles', e)
  } finally {
    loadingRoles.value = false
  }
}

const globalRoles = computed(() => roleList.value.filter(role => role?.is_active !== false))

const activeRoles = computed(() => globalRoles.value)

const groupedRoles = computed(() => {
  const groups = {
    system: [],
    project: [],
  }
  for (const role of activeRoles.value) {
    if (groups[role.level]) {
      groups[role.level].push(role)
    }
  }
  return groups
})

const roleLevelSummary = computed(() => ([
  { key: 'system', label: t('系统级角色'), count: groupedRoles.value.system.length },
  { key: 'project', label: t('项目级角色'), count: groupedRoles.value.project.length },
]))

function getRoleLevelLabel(level) {
  const map = { system: t('系统级'), project: t('项目级') }
  return map[level] || level
}

// 初始化默认选中角色
watch(activeRoles, (roles) => {
  if (!roles.length) {
    selectedRole.value = null
    return
  }

  const matchedRole = selectedRole.value
    ? roles.find(role => role.id === selectedRole.value.id)
    : null

  selectedRole.value = matchedRole || roles[0]
}, { immediate: true })

// ---------------- 角色与权限状态 ----------------
const showRoleModal = ref(false)
const isEditRole = ref(false)
const roleForm = reactive({
  id: null,
  name: '',
  code: '',
  description: '',
  level: 'project',
  permission_ids: []
})

// 权限点列表（分组）
const permissionList = ref([])
const permissionMatrix = ref(null)

async function fetchPermissions() {
  try {
    permissionList.value = await api.rbac.listPermissions()
  } catch (e) {
    console.error('Failed to fetch permissions', e)
  }
}

async function fetchPermissionMatrix() {
  loadingMatrix.value = true
  try {
    permissionMatrix.value = await api.rbac.getMatrix()
  } catch (e) {
    console.warn('Failed to fetch permission matrix:', e?.message || e)
    permissionMatrix.value = null
  } finally {
    loadingMatrix.value = false
  }
}

function getPermissionsByModule() {
  if (!permissionMatrix.value?.permissions) return []
  const map = {}
  for (const perm of permissionMatrix.value.permissions) {
    if (!map[perm.module]) map[perm.module] = []
    map[perm.module].push(perm)
  }
  return Object.entries(map).map(([module, perms]) => ({ module, permissions: perms }))
}

const groupPermissions = computed(() => {
  const map = {}
  for (const perm of permissionList.value) {
    if (!map[perm.module]) map[perm.module] = []
    map[perm.module].push(perm)
  }
  return map
})

function isPermCheckedForRole(roleId, permId) {
  if (!permissionMatrix.value?.matrix) return false
  const row = permissionMatrix.value.matrix.find(m => m.permission_id === permId)
  return row?.role_ids?.includes(roleId) || false
}

async function togglePermission(roleId, permId, checked) {
  if (!ensureSystemPermission(canManageRoles.value, t('当前账号缺少“管理角色”权限，暂不可修改权限矩阵'))) return
  if (!permissionMatrix.value) return
  const matrix = {}
  for (const row of permissionMatrix.value.matrix) {
    const ids = [...(row.role_ids || [])]
    if (row.permission_id === permId) {
      if (checked && !ids.includes(roleId)) ids.push(roleId)
      if (!checked) {
        const idx = ids.indexOf(roleId)
        if (idx > -1) ids.splice(idx, 1)
      }
    }
    matrix[row.permission_id] = ids
  }
  try {
    await api.rbac.updateMatrix(matrix)
    await fetchPermissionMatrix()
  } catch (e) {
    message.error(t('更新权限失败'))
  }
}

async function openAddRoleModal() {
  if (!ensureSystemPermission(canManageRoles.value, t('当前账号缺少“管理角色”权限，暂不可新增角色'))) return
  isEditRole.value = false
  roleForm.id = null
  roleForm.name = ''
  roleForm.code = ''
  roleForm.description = ''
  roleForm.level = 'project'
  roleForm.permission_ids = []
  showRoleModal.value = true
}

function formatUserRoleSummary(user) {
  if (!user?.roles?.length) {
    return t('未分配')
  }
  const systemCount = user.roles.filter(role => role.scope_type === 'system').length
  const projectCount = user.roles.filter(role => role.scope_type === 'project').length
  const parts = []
  if (systemCount) parts.push(t('系统 {0}', [systemCount]))
  if (projectCount) parts.push(t('项目 {0}', [projectCount]))
  return parts.join(' / ')
}

function getUserStatusLabel(user) {
  const mapping = {
    pending_initial_password: t('首次改密'),
    active: t('活跃'),
    disabled: t('已停用'),
    locked: t('已锁定'),
  }
  return mapping[user?.status] || (user?.is_active ? t('活跃') : t('已停用'))
}

const selectedBindingRole = computed(() => {
  return globalRoles.value.find(role => role.id === userRoleBindingForm.role_id) || null
})

const bindingScopeTypeLabel = computed(() => {
  const role = selectedBindingRole.value
  if (!role) return t('请先选择角色')
  if (role.level === 'system') return t('系统级')
  if (role.level === 'project') return t('项目级')
  return role.level
})

const bindingScopeNeedsId = computed(() => {
  const role = selectedBindingRole.value
  return !!role && role.level !== 'system'
})

async function selectUserForRoleBindings(user) {
  selectedUserForBindings.value = user
  selectedUserRoleBindings.value = [...(user.roles || [])]
  userRoleBindingForm.role_id = null
  userRoleBindingForm.scope_id = null
  userRoleBindingForm.granted_reason = 'system_settings_manual_bind'
}

async function submitUserRoleBinding() {
  if (!ensureSystemPermission(canManageUsers.value, t('当前账号缺少“管理用户”权限，暂不可分配角色'))) return
  if (!selectedUserForBindings.value || !userRoleBindingForm.role_id) {
    message.warning(t('请先选择用户和角色'))
    return
  }
  if (bindingScopeNeedsId.value && !userRoleBindingForm.scope_id) {
    message.warning(t('请填写作用域 ID'))
    return
  }
  try {
    const role = selectedBindingRole.value
    const payload = {
      role_id: userRoleBindingForm.role_id,
      scope_type: role?.level || 'system',
      scope_id: bindingScopeNeedsId.value ? userRoleBindingForm.scope_id : null,
      granted_reason: userRoleBindingForm.granted_reason,
    }
    await api.users.assignRole(selectedUserForBindings.value.id, payload)
    await fetchUsers()
    const refreshed = userList.value.find(item => item.id === selectedUserForBindings.value.id)
    if (refreshed) {
      await selectUserForRoleBindings(refreshed)
    }
    message.success(t('角色绑定已添加'))
  } catch (e) {
    message.error(t('添加角色绑定失败'))
  }
}

async function removeUserRoleBinding(binding) {
  if (!ensureSystemPermission(canManageUsers.value, t('当前账号缺少“管理用户”权限，暂不可移除角色绑定'))) return
  if (!selectedUserForBindings.value) return
  try {
    await api.users.removeRole(selectedUserForBindings.value.id, binding.id)
    await fetchUsers()
    const refreshed = userList.value.find(item => item.id === selectedUserForBindings.value.id)
    if (refreshed) {
      await selectUserForRoleBindings(refreshed)
    }
    message.success(t('角色绑定已移除'))
  } catch (e) {
    message.error(t('移除角色绑定失败'))
  }
}


async function editRole(role) {
  if (!ensureSystemPermission(canManageRoles.value, t('当前账号缺少“管理角色”权限，暂不可编辑角色'))) return
  isEditRole.value = true
  roleForm.id = role.id
  roleForm.name = role.name
  roleForm.code = role.code
  roleForm.description = role.description || ''
  roleForm.level = role.level || 'project'
  roleForm.permission_ids = role.permissions?.map(p => p.id) || []
  showRoleModal.value = true
}

async function removeRole(roleId) {
  if (!ensureSystemPermission(canManageRoles.value, t('当前账号缺少“管理角色”权限，暂不可删除角色'))) return
  Modal.confirm({
    title: t('确认删除'),
    content: t('确定要删除此自定义角色吗？删除后该角色下的成员将失去相关权限。'),
    okText: t('确定'),
    cancelText: t('取消'),
    async onOk() {
      try {
        await api.rbac.deleteRole(roleId)
        message.success(t('删除成功'))
        await fetchRoles()
      } catch (e) {
        message.error(t('删除失败'))
      }
    }
  })
}

async function submitRole() {
  if (!ensureSystemPermission(canManageRoles.value, t('当前账号缺少“管理角色”权限，暂不可保存角色'))) return
  if (!roleForm.name.trim()) {
    message.warning(t('请输入角色名称'))
    return
  }
  try {
    if (isEditRole.value) {
      await api.rbac.updateRole(roleForm.id, {
        name: roleForm.name,
        description: roleForm.description,
        permission_ids: roleForm.permission_ids
      })
      message.success(t('修改角色成功'))
    } else {
      await api.rbac.createRole({
        name: roleForm.name,
        code: roleForm.code || roleForm.name.toLowerCase().replace(/\s+/g, '_'),
        description: roleForm.description,
        level: roleForm.level,
        permission_ids: roleForm.permission_ids
      })
      message.success(t('创建新角色成功'))
    }
    showRoleModal.value = false
    await fetchRoles()
  } catch (e) {
    // 错误已由 request.ts 拦截器显示，这里不再重复提示
    console.error('Submit role failed:', e)
  }
}

// 权限矩阵数据（从 API 加载）
const permissionsData = computed(() => {
  if (!permissionMatrix.value) return []
  return getPermissionsByModule()
})

// 矩阵视图数据结构
const matrixGroups = computed(() => permissionsData.value || [])
const matrixRoles = computed(() => {
  const pm = permissionMatrix.value
  if (!pm) return []
  return Array.isArray(pm.roles) ? pm.roles.filter(role => role?.is_active !== false) : []
})

// 审计日志
const auditLogs = ref([])
const auditTotal = ref(0)
const auditPage = ref(1)
const auditPageSize = ref(20)
const auditFilters = reactive({
  action: null,
  module: null,
  start_date: null,
  end_date: null,
  keyword: ''
})
const dateRange = ref(null)

// 审计日志详情模态框
const showAuditDetailModal = ref(false)
const currentAuditLog = ref(null)

function openAuditDetail(log) {
  currentAuditLog.value = log
  showAuditDetailModal.value = true
}

// ---- 用户工具函数 ----
let userSearchTimer = null
function handleUserSearch() {
  clearTimeout(userSearchTimer)
  userSearchTimer = setTimeout(() => {
    currentPage.value = 1
    fetchUsers()
  }, 400)
}

const avatarColors = [
  '#4f46e5', '#0891b2', '#059669', '#d97706', '#dc2626',
  '#7c3aed', '#db2777', '#ea580c', '#16a34a', '#0d9488',
]
function getAvatarColor(name = '') {
  const idx = name.charCodeAt(0) % avatarColors.length
  return `${avatarColors[idx]  }22`
}

function onAuditDateChange(dates) {
  if (dates && dates.length === 2) {
    auditFilters.start_date = dates[0] ? dates[0].format('YYYY-MM-DD') : null
    auditFilters.end_date = dates[1] ? dates[1].format('YYYY-MM-DD') : null
  } else {
    auditFilters.start_date = null
    auditFilters.end_date = null
  }
  fetchAuditLogs()
}

function handleAuditModuleChange(value) {
  auditFilters.module = value || null
  auditPage.value = 1
  fetchAuditLogs()
}

function handleAuditActionChange(value) {
  auditFilters.action = value || null
  auditPage.value = 1
  fetchAuditLogs()
}

function handleAuditPageChange(page) {
  auditPage.value = page
  fetchAuditLogs()
}

async function fetchAuditLogs() {
  loadingAuditLogs.value = true
  try {
    const res = await api.auditLogs.list({
      page: auditPage.value,
      page_size: auditPageSize.value,
      action: auditFilters.action || undefined,
      module: auditFilters.module || undefined,
      start_date: auditFilters.start_date || undefined,
      end_date: auditFilters.end_date || undefined,
    })
    auditLogs.value = res.items || []
    auditTotal.value = res.total || 0
  } catch (e) {
    console.error('Failed to fetch audit logs', e)
    auditLogs.value = []
    auditTotal.value = 0
  } finally {
    loadingAuditLogs.value = false
  }
}

const notificationConfig = reactive({
  enableInbox: true,
  defaultChannels: ['站内信'],
  reminderInterval: '12 小时',
  escalationInterval: '24 小时',
  requireAuditLog: true,
})

async function fetchNotificationConfig() {
  return notificationConfig
}

async function saveNotificationConfig() {
  message.success(t('通知配置已保存'))
}



// ============ 辅助方法 ============

function formatDate(dateStr) {
  return dateStr ? formatAppDateTime(dateStr) : '—'
}

// ========== 进化仪表盘方法 ==========
// 所有方法已迁移到 SystemEvolutionPanel 组件中

// ========== 组织与权限数据加载 ==========
async function loadOrgTabData() {
  if (rbacTab.value === 'users') {
    await Promise.all([fetchUsers(), fetchRoles()])
    return
  }
  if (rbacTab.value === 'roles') {
    await Promise.all([fetchRoles(), fetchPermissions(), fetchPermissionMatrix()])
    return
  }
  if (rbacTab.value === 'depts') {
    await fetchDepartments()
    await fetchDepartmentUsers()
    return
  }
}

async function fetchPluginEntries() {
  try {
    const res = await api.plugins.list({ silentError: true })
    const plugins = res?.data?.plugins || res?.plugins || []
    pluginEntries.value = plugins
      .filter(plugin => plugin.enabled !== false)
      .flatMap(plugin => Array.isArray(plugin.frontend_entries) ? plugin.frontend_entries : [])
  } catch {
    pluginEntries.value = []
  }
}

function syncActiveTabFromRoute(tab = route.query.tab) {
  const tabKey = typeof tab === 'string' ? tab : ''
  if (tabKey === 'model-library' || tabKey === 'industry-knowledge') {
    router.replace({ name: 'platform-assets', query: { tab: tabKey } })
    return
  }
  // 用户 2026-09-30：「注册邀请」页签已从「组织与权限」移除（邀请用户改为用户菜单「用户与组织」下的
  // 独立右栏标签）。这里保留对旧链接 ?tab=registration-invites / training-invites 的兼容，
  // 但**不再把 rbacTab 设成已不存在的键**（那会让组织与权限面板空白），而是落到「用户管理」。
  if (tabKey === 'registration-invites' || tabKey === 'training-invites') {
    activeTab.value = 'org'
    rbacTab.value = 'users'
    return
  }
  if (route.query.tab === 'llm') {
    activeTab.value = 'llm'
    return
  }
  if (tabKey === 'license') {
    if (hasLicensePlugin.value) activeTab.value = 'license'
    return
  }
  if (settingsTabKeys.has(tabKey)) {
    activeTab.value = tabKey
  }
}

onMounted(async () => {
  await fetchPluginEntries()
  // 用户 2026-09-30：作为项目右栏标签（传了 only-section）时**不要**再按路由同步 tab ——
  // 原来这行会把 props 指定的分区覆盖掉，导致"插件管理/参数配置/产品授权"都渲染成同一个分区。
  if (!props.onlySection) syncActiveTabFromRoute()
  await authzStore.ensureLoaded()
  if (activeTab.value === 'org') {
    await loadOrgTabData()
  }
  // Load data for default tab
  if (activeTab.value === 'audit') {
    await fetchAuditLogs()
  }
  if (activeTab.value === 'notifications') {
    await fetchNotificationConfig()
  }

})

// Watch tab changes to lazy-load data
watch(activeTab, async (tab) => {
  if (tab === 'org') {
    await loadOrgTabData()
  }
  if (tab === 'audit') {
    await fetchAuditLogs()
  }
  if (tab === 'notifications') {
    await fetchNotificationConfig()
  }
})

watch(rbacTab, async (tab) => {
  if (tab === 'users') {
    if (roleList.value.length === 0) await fetchRoles()
    await fetchUsers()
  }
  if (tab === 'roles') {
    if (roleList.value.length === 0) await fetchRoles()
    await Promise.all([fetchPermissions(), fetchPermissionMatrix()])
  }
  if (tab === 'depts') {
    await fetchDepartments()
    await fetchDepartmentUsers()
  }
})

watch(selectedDeptId, async () => {
  if (rbacTab.value !== 'depts') return
  await fetchDepartmentUsers()
})

watch(deptMemberSearchText, async () => {
  if (rbacTab.value !== 'depts' || !selectedDeptId.value) return
  await fetchDepartmentUsers()
})

watch(() => route.query.tab, (tab) => {
  if (!props.onlySection) syncActiveTabFromRoute(tab)
})
</script>

<template>
  <div
    class="system-settings-page"
    :class="{ 'is-embedded': Boolean(props.onlySection) }"
    data-ai-guide="system-settings"
  >
    <div class="page-layout">
      <!-- 左侧配置项导航（用户 2026-09-30：作为右栏标签用时整块隐藏，分区切换由标签本身承担） -->
      <div
        v-if="!props.onlySection"
        class="settings-nav"
      >
        <div
          class="nav-item"
          :class="{ active: activeTab === 'org' }"
          @click="activeTab = 'org'"
        >
          <svg
            width="18"
            height="18"
            viewBox="0 0 24 24"
            fill="none"
            stroke="currentColor"
            stroke-width="2"
          >
            <path d="M17 21v-2a4 4 0 0 0-4-4H5a4 4 0 0 0-4 4v2" />
            <circle
              cx="9"
              cy="7"
              r="4"
            />
            <path d="M23 21v-2a4 4 0 0 0-3-3.87" />
            <path d="M16 3.13a4 4 0 0 1 0 7.75" />
          </svg>
          <span>{{ $t('组织与权限') }}</span>
        </div>
        <div
          v-if="!fusionShell"
          class="nav-item"
          :class="{ active: activeTab === 'llm' }"
          @click="activeTab = 'llm'"
        >
          <svg
            width="18"
            height="18"
            viewBox="0 0 24 24"
            fill="none"
            stroke="currentColor"
            stroke-width="2"
          >
            <path d="M12 2a2 2 0 0 1 2 2c0 .74-.4 1.39-1 1.73V7h1a7 7 0 0 1 7 7h1a1 1 0 0 1 1 1v3a1 1 0 0 1-1 1h-1v1a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-1H2a1 1 0 0 1-1-1v-3a1 1 0 0 1 1-1h1a7 7 0 0 1 7-7h1V5.73c-.6-.34-1-.99-1-1.73a2 2 0 0 1 2-2z" />
            <path d="M9 12h6" />
            <path d="M12 9v6" />
          </svg>
          <span>{{ $t('大模型配置') }}</span>
        </div>
        <!-- 用户 2026-09-30：**「通知策略」整块删除**（用户："通知策略现在没有什么用，就直接干掉"）。
             原导航项与 SystemNotificationPanel 一起移除。 -->
        <div
          class="nav-item"
          :class="{ active: activeTab === 'audit' }"
          @click="activeTab = 'audit'"
        >
          <svg
            width="18"
            height="18"
            viewBox="0 0 24 24"
            fill="none"
            stroke="currentColor"
            stroke-width="2"
          >
            <path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z" />
            <polyline points="14 2 14 8 20 8" />
            <line
              x1="16"
              y1="13"
              x2="8"
              y2="13"
            />
            <line
              x1="16"
              y1="17"
              x2="8"
              y2="17"
            />
            <polyline points="10 9 9 9 8 9" />
          </svg>
          <span>{{ $t('审计管理') }}</span>
        </div>
        <div
          class="nav-item"
          :class="{ active: activeTab === 'logs' }"
          @click="activeTab = 'logs'"
        >
          <svg
            width="18"
            height="18"
            viewBox="0 0 24 24"
            fill="none"
            stroke="currentColor"
            stroke-width="2"
          >
            <path d="M4 5h16" />
            <path d="M4 10h16" />
            <path d="M4 15h10" />
            <path d="M4 20h7" />
            <circle cx="19" cy="17" r="3" />
            <path d="M21.5 19.5L23 21" />
          </svg>
          <span>{{ $t('日志管理') }}</span>
        </div>
        <div
          class="nav-item"
          :class="{ active: activeTab === 'plugins' }"
          @click="activeTab = 'plugins'"
        >
          <svg
            width="18"
            height="18"
            viewBox="0 0 24 24"
            fill="none"
            stroke="currentColor"
            stroke-width="2"
          >
            <path d="M8 3h8v5h5v8h-5v5H8v-5H3V8h5V3z" />
            <path d="M8 8h8v8H8z" />
          </svg>
          <span>{{ $t('插件管理') }}</span>
        </div>
        <div
          class="nav-item"
          :class="{ active: activeTab === 'performance' }"
          @click="activeTab = 'performance'"
        >
          <svg
            width="18"
            height="18"
            viewBox="0 0 24 24"
            fill="none"
            stroke="currentColor"
            stroke-width="2"
          >
            <path d="M13 2 3 14h7l-1 8 10-12h-7l1-8z" />
          </svg>
          <span>{{ $t('参数配置') }}</span>
        </div>
        <div
          class="nav-item"
          :class="{ active: activeTab === 'integrations' }"
          @click="activeTab = 'integrations'"
        >
          <svg
            width="18"
            height="18"
            viewBox="0 0 24 24"
            fill="none"
            stroke="currentColor"
            stroke-width="2"
          >
            <circle cx="7.5" cy="15.5" r="5.5" />
            <path d="M21 2l-9.6 9.6" />
            <path d="M15.5 7.5l3 3L22 7l-3-3" />
          </svg>
          <span>{{ $t('集成密钥') }}</span>
        </div>
        <div
          v-if="hasLicensePlugin"
          class="nav-item"
          :class="{ active: activeTab === 'license' }"
          @click="activeTab = 'license'"
        >
          <svg
            width="18"
            height="18"
            viewBox="0 0 24 24"
            fill="none"
            stroke="currentColor"
            stroke-width="2"
          >
            <path d="M15 7a4 4 0 1 0-3.4 3.95L9 13.5V16h2.5L14 13.5V11h2.5L19 8.5V7h-4Z" />
            <path d="M4 20h16" />
          </svg>
          <span>{{ $t('产品授权') }}</span>
        </div>
        <div
          class="nav-item"
          :class="{ active: $route.name === 'platform-settings-ai' }"
          @click="$router.push({ name: 'platform-settings-ai' })"
        >
          <svg
            width="18"
            height="18"
            viewBox="0 0 24 24"
            fill="none"
            stroke="currentColor"
            stroke-width="2"
          >
            <path d="M12 3l7 4v5c0 5-3.5 8.5-7 9-3.5-.5-7-4-7-9V7l7-4Z" />
            <path d="M9.5 12.5l1.8 1.8 3.2-4.3" />
          </svg>
          <span>{{ $t('AI治理中心') }}</span>
        </div>
      </div>

      <!-- 右侧配置内容 -->
      <div class="settings-content">
        <SystemOrgPanel
          v-show="activeTab === 'org'"
          :rbac-tab="rbacTab"
          :member-search-text="memberSearchText"
          :user-role-filter="userRoleFilter"
          :user-status-filter="userStatusFilter"
          :global-roles="globalRoles"
          :total-filtered="totalFiltered"
          :loading-users="loadingUsers"
          :paginated-users="paginatedUsers"
          :page-size="pageSize"
          :current-page="currentPage"
          :page-start="pageStart"
          :page-end="pageEnd"
          :selected-user-for-bindings="selectedUserForBindings"
          :selected-user-role-bindings="selectedUserRoleBindings"
          :user-role-binding-form="userRoleBindingForm"
          :binding-scope-type-label="bindingScopeTypeLabel"
          :binding-scope-needs-id="bindingScopeNeedsId"
          :can-manage-users="canManageUsers"
          :can-unlock-users="canUnlockUsers"
          :can-manage-roles="canManageRoles"
          :can-manage-departments="canManageDepartments"
          :role-level-summary="roleLevelSummary"
          :grouped-roles="groupedRoles"
          :loading-roles="loadingRoles"
          :selected-role="selectedRole"
          :loading-matrix="loadingMatrix"
          :matrix-roles="matrixRoles"
          :matrix-groups="matrixGroups"
          :loading-departments="loadingDepartments"
          :dept-search-text="deptSearchText"
          :filtered-dept-tree="filteredDeptTree"
          :selected-dept-keys="selectedDeptKeys"
          :expanded-dept-keys="expandedDeptKeys"
          :current-dept-node="currentDeptNode"
          :dept-member-search-text="deptMemberSearchText"
          :dept-user-total="deptUserTotal"
          :loading-dept-users="loadingDeptUsers"
          :dept-user-list="deptUserList"
          :get-avatar-color="getAvatarColor"
          :format-user-role-summary="formatUserRoleSummary"
          :get-user-status-label="getUserStatusLabel"
          :format-date="formatDate"
          :get-role-level-label="getRoleLevelLabel"
          :is-perm-checked-for-role="isPermCheckedForRole"
          :get-selected-dept-parent="getSelectedDeptParent"
          :handle-user-search="handleUserSearch"
          :fetch-users="fetchUsers"
          :open-add-member-modal="openAddMemberModal"
          :edit-member="editMember"
          :reset-user-password="resetUserPassword"
          :select-user-for-role-bindings="selectUserForRoleBindings"
          :toggle-user-active="toggleUserActive"
          :unlock-user="unlockUser"
          :remove-member="removeMember"
          :submit-user-role-binding="submitUserRoleBinding"
          :remove-user-role-binding="removeUserRoleBinding"
          :open-add-role-modal="openAddRoleModal"
          :edit-role="editRole"
          :remove-role="removeRole"
          :toggle-permission="togglePermission"
          :open-add-dept-modal="openAddDeptModal"
          :handle-dept-select="handleDeptSelect"
          :open-edit-dept-modal="openEditDeptModal"
          :delete-dept="deleteDept"
          @update:rbac-tab="rbacTab = $event"
          @update:member-search-text="memberSearchText = $event"
          @update:user-role-filter="userRoleFilter = $event"
          @update:user-status-filter="userStatusFilter = $event"
          @update:current-page="currentPage = $event"
          @update:selected-role="selectedRole = $event"
          @update:dept-search-text="deptSearchText = $event"
          @update:dept-member-search-text="deptMemberSearchText = $event"
        />

        <!-- 大模型配置：融合模式下由平台统一管理，本页不再提供 -->
        <div
          v-if="!fusionShell"
          v-show="activeTab === 'llm'"
          data-ai-guide="system-llm-config"
        >
          <SystemLLMPanel />
        </div>

        <!-- 用户 2026-09-30：「通知策略」面板已删除（连同上方导航项与 import）。 -->

        <!-- 审计管理 -->
        <SystemAuditPanel
          v-show="activeTab === 'audit'"
          :audit-logs="auditLogs"
          :audit-total="auditTotal"
          :audit-page="auditPage"
          :audit-page-size="auditPageSize"
          :audit-filters="auditFilters"
          :date-range="dateRange"
          :loading="loadingAuditLogs"
          :format-date="formatDate"
          @update:date-range="onAuditDateChange"
          @update:module="handleAuditModuleChange"
          @update:action="handleAuditActionChange"
          @open-detail="openAuditDetail"
          @change-page="handleAuditPageChange"
        />

        <div
          v-if="activeTab === 'logs'"
          class="settings-panel settings-panel-logs"
        >
          <SystemLogPanel />
        </div>

        <SystemPluginPanel
          v-show="activeTab === 'plugins'"
        />

        <SystemOntologyIntegrationPanel
          v-show="activeTab === 'integrations'"
        />

        <div
          v-show="activeTab === 'performance'"
          class="settings-panel settings-panel-perf"
        >
          <SystemPerformancePanel />
        </div>

        <SystemLicensePanel
          v-if="hasLicensePlugin"
          v-show="activeTab === 'license'"
        />
      </div>

      <a-modal
        v-model:open="showAuditDetailModal"
        :title="$t('审计详情')"
        width="760px"
        :footer="null"
      >
        <div
          v-show="currentAuditLog"
          class="audit-detail-modal"
        >
          <div class="audit-detail-list">
            <div class="audit-detail-row">
              <span class="audit-detail-label">{{ $t('时间') }}</span>
              <span class="audit-detail-value">{{ formatDate(currentAuditLog.created_at) }}</span>
            </div>
            <div class="audit-detail-row">
              <span class="audit-detail-label">{{ $t('操作人') }}</span>
              <span class="audit-detail-value">{{ currentAuditLog.user_full_name || currentAuditLog.user_username || $t('系统') }}</span>
            </div>
            <div class="audit-detail-row">
              <span class="audit-detail-label">{{ $t('动作') }}</span>
              <span class="audit-detail-value">{{ currentAuditLog.action || '-' }}</span>
            </div>
            <div class="audit-detail-row">
              <span class="audit-detail-label">{{ $t('模块') }}</span>
              <span class="audit-detail-value">{{ currentAuditLog.module || '-' }}</span>
            </div>
            <div class="audit-detail-row">
              <span class="audit-detail-label">{{ $t('资源类型') }}</span>
              <span class="audit-detail-value">{{ currentAuditLog.resource_type || '-' }}</span>
            </div>
            <div class="audit-detail-row">
              <span class="audit-detail-label">{{ $t('资源ID') }}</span>
              <span class="audit-detail-value">{{ currentAuditLog.resource_id || '-' }}</span>
            </div>
            <div class="audit-detail-row">
              <span class="audit-detail-label">{{ $t('IP地址') }}</span>
              <span class="audit-detail-value">{{ currentAuditLog.ip_address || '-' }}</span>
            </div>
          </div>

          <div class="audit-detail-section">
            <h3 class="audit-detail-section-title"> {{ $t('变更前') }} </h3>
            <pre class="json-block">{{ JSON.stringify(currentAuditLog.old_value || {}, null, 2) }}</pre>
          </div>

          <div class="audit-detail-section">
            <h3 class="audit-detail-section-title"> {{ $t('变更后') }} </h3>
            <pre class="json-block">{{ JSON.stringify(currentAuditLog.new_value || {}, null, 2) }}</pre>
          </div>
        </div>
      </a-modal>

      <MemberFormModal
        v-model:open="showAddMemberModal"
        :is-edit-member="isEditMember"
        :member-form="memberForm"
        :global-roles="globalRoles"
        :dept-list="deptList"
        @submit="submitMember"
      />

      <a-modal
        v-model:open="passwordResetResultOpen"
        :title="$t('密码已重置')"
        width="500px"
        :footer="null"
        :mask-closable="false"
        @after-close="clearPasswordResetResult"
      >
        <div class="password-reset-result">
          <CheckCircleFilled class="password-reset-result__icon" />
          <h3>{{ $t('\u007b0\u007d 的临时密码已生成', [passwordResetResult.userName]) }}</h3>
          <a-alert
            type="warning"
            show-icon
            :message="$t('临时密码仅在此处显示一次')"
            :description="$t('请立即复制并通过安全方式交给该用户。用户首次登录后必须修改密码。')"
          />
          <div class="temporary-password-row">
            <a-input
              :value="passwordResetResult.temporary_password"
              readonly
              :aria-label="$t('临时密码')"
            />
            <a-button
              type="primary"
              @click="copyTemporaryPassword"
            >
              <template #icon>
                <CopyOutlined />
              </template> {{ $t('复制临时密码') }} </a-button>
          </div>
          <div class="password-reset-result__footer">
            <a-button
              type="primary"
              @click="passwordResetResultOpen = false"
            > {{ $t('完成') }} </a-button>
          </div>
        </div>
      </a-modal>

      <DepartmentFormModal
        v-model:open="showDeptModal"
        :is-edit-dept="isEditDept"
        :dept-form="deptForm"
        :dept-list="deptList"
        @submit="submitDept"
      />

      <RoleFormModal
        v-model:open="showRoleModal"
        :is-edit-role="isEditRole"
        :role-form="roleForm"
        :permission-list="permissionList"
        :group-permissions="groupPermissions"
        @submit="submitRole"
      />
    </div>
  </div>
</template>

<style scoped>
.password-reset-result {
  padding-top: 4px;
  text-align: center;
}

.password-reset-result__icon {
  color: #52c41a;
  font-size: 42px;
}

.password-reset-result h3 {
  margin: 12px 0 18px;
  color: #1e293b;
  font-size: 17px;
  font-weight: 600;
}

.temporary-password-row {
  display: grid;
  grid-template-columns: minmax(0, 1fr) auto;
  gap: 8px;
  margin-top: 20px;
}

.temporary-password-row :deep(.ant-input) {
  color: #0f172a;
  font-family: Consolas, 'Courier New', monospace;
  font-size: 16px;
  font-weight: 600;
  letter-spacing: 0;
}

.password-reset-result__footer {
  display: flex;
  justify-content: flex-end;
  margin-top: 24px;
}

.system-settings-page {
  height: calc(100vh - 56px);
  background: #f8fafc;
}

.page-layout {
  display: grid;
  grid-template-columns: 240px 1fr;
  grid-template-rows: 1fr;
  height: 100%;
  overflow: hidden;
}

/* 左侧导航 */
.settings-nav {
  background: #ffffff;
  border-right: 1px solid #e2e8f0;
  padding: 20px 12px;
  display: flex;
  flex-direction: column;
  gap: 4px;
  overflow-y: auto;
}

.nav-item {
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 12px 16px;
  border-radius: 8px;
  font-size: 14px;
  font-weight: 500;
  color: #64748b;
  cursor: pointer;
  transition: all 0.3s ease;
}

.nav-item:hover {
  background: #f1f5f9;
  color: var(--color-accent-hover);
}

.nav-item.active {
  background: var(--color-accent-soft);
  color: var(--color-accent-hover);
  box-shadow: inset 0 0 0 1px var(--color-accent-border);
  font-weight: 600;
}

.nav-item svg {
  flex-shrink: 0;
}

.nav-badge {
  margin-left: auto;
  padding: 2px 8px;
  background: #f1f5f9;
  border-radius: 12px;
  font-size: 12px;
  font-weight: 600;
  color: #475569;
}

.overview-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(300px, 1fr));
  gap: 20px;
}

.overview-card {
  background: #f8fafc;
  border-radius: 8px;
  padding: 20px;
  border: 1px solid #e2e8f0;
}

.overview-card h3 {
  margin: 0 0 16px 0;
  font-size: 16px;
  color: #1e293b;
  border-bottom: 1px solid #e2e8f0;
  padding-bottom: 8px;
}

.stat-row {
  display: flex;
  justify-content: space-between;
  margin-bottom: 12px;
  font-size: 14px;
  color: #475569;
}

.stat-row strong {
  color: #0f172a;
}

.nav-item.active .nav-badge {
  background: var(--color-accent);
  color: #ffffff;
}

/* 右侧内容 */
.settings-content {
  overflow-y: auto;
  padding: 24px;
  height: 100%;
  box-sizing: border-box;
}

.settings-panel {
  background: #ffffff;
  border-radius: 12px;
  border: 1px solid #e2e8f0;
  overflow: hidden;
  height: 100%;
  box-sizing: border-box;
}

/* 性能调度面板内容较长：跟随内容高度、保留内边距，随右侧区域滚动。 */
.settings-panel-perf {
  height: auto;
  min-height: 100%;
  padding: 24px;
  overflow: visible;
}

.panel-header {
  padding: 24px;
  border-bottom: 1px solid #e2e8f0;
}

.panel-header h2 {
  font-size: 18px;
  font-weight: 600;
  color: #1e293b;
  margin: 0 0 8px 0;
}

.panel-desc {
  font-size: 14px;
  color: #64748b;
  margin: 0;
}

.panel-body {
  padding: 24px;
}

.header-with-action {
  display: flex;
  justify-content: space-between;
  align-items: flex-start;
  gap: 16px;
  margin-bottom: 24px;
}

.panel-title {
  font-size: 18px;
  font-weight: 600;
  color: #020617;
  margin: 0 0 8px 0;
}

.summary-grid {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 16px;
}

.summary-card {
  padding: 16px 18px;
  border: 1px solid #e2e8f0;
  border-radius: 10px;
  background: linear-gradient(180deg, #ffffff 0%, #f8fafc 100%);
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.summary-card strong {
  font-size: 16px;
  color: #0f172a;
}

.summary-label {
  font-size: 12px;
  color: #64748b;
}

.project-center-table {
  border: 1px solid #e2e8f0;
  border-radius: 12px;
  overflow: hidden;
}

.tag {
  display: inline-flex;
  align-items: center;
  padding: 2px 8px;
  border-radius: 999px;
  font-size: 12px;
  font-weight: 500;
}

.tag-active {
  color: #166534;
  background: #dcfce7;
}

.tag-warning {
  color: #b45309;
  background: #fef3c7;
}

.tag-archived {
  color: #475569;
  background: #e2e8f0;
}

.empty-table-cell {
  padding: 24px 12px;
  color: #64748b;
  text-align: center;
}

.pagination-wrapper {
  display: flex;
  justify-content: space-between;
  align-items: center;
  padding: 16px 24px;
  border-top: 1px solid #e2e8f0;
  background: #fff;
}

.page-info {
  font-size: 13px;
  color: #64748b;
}

.page-controls {
  display: flex;
  align-items: center;
  gap: 12px;
}

.page-btn {
  padding: 6px 12px;
  border: 1px solid #cbd5e1;
  background: #fff;
  border-radius: 6px;
  font-size: 13px;
  cursor: pointer;
  color: #475569;
}

.page-btn:disabled {
  opacity: 0.5;
  cursor: not-allowed;
  background: #f8fafc;
}

.page-btn:not(:disabled):hover {
  border-color: var(--color-accent-border);
  color: var(--color-accent-hover);
}

.page-current {
  font-size: 13px;
  font-weight: 600;
  color: #1e293b;
}

.data-auth-config {
  display: flex;
  flex-direction: column;
  gap: 12px;
  padding: 16px;
  background: #f8fafc;
  border: 1px solid #e2e8f0;
  border-radius: 8px;
}

.toolbar-actions {
  display: flex;
  gap: 12px;
}

.mt-4 {
  margin-top: 16px;
}

/* 成员列表 */
.members-main {
  flex: 1;
  display: flex;
  flex-direction: column;
  background: #fff;
}

.members-toolbar {
  padding: 16px 24px;
  display: flex;
  justify-content: space-between;
  align-items: center;
  border-bottom: 1px solid #e2e8f0;
}

.search-box {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 8px 16px;
  background: #f8fafc;
  border: 1px solid #e2e8f0;
  border-radius: 8px;
  width: 280px;
}

.search-box input {
  border: none;
  background: transparent;
  outline: none;
  font-size: 14px;
  width: 100%;
}

.data-table {
  width: 100%;
  border-collapse: collapse;
}

.data-table th, .data-table td {
  padding: 16px 24px;
  text-align: left;
  border-bottom: 1px solid #f1f5f9;
}

.data-table th {
  font-size: 13px;
  font-weight: 600;
  color: #64748b;
  background: #f8fafc;
}

.data-table td {
  font-size: 14px;
  color: #334155;
}

.audit-detail-modal {
  display: flex;
  flex-direction: column;
  gap: 16px;
}

.audit-detail-list {
  display: flex;
  flex-direction: column;
  gap: 1px;
  background: #e5e7eb;
  border: 1px solid #e5e7eb;
  border-radius: 6px;
  overflow: hidden;
}

.audit-detail-row {
  display: grid;
  grid-template-columns: 100px 1fr;
  gap: 16px;
  padding: 12px 16px;
  background: #fff;
  align-items: start;
}

.audit-detail-label {
  font-size: 13px;
  color: #6b7280;
}

.audit-detail-value {
  font-size: 13px;
  color: #111827;
  word-break: break-all;
}

.audit-detail-section {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.audit-detail-section-title {
  margin: 0;
  font-size: 14px;
  font-weight: 600;
  color: #374151;
}

.json-block {
  margin: 0;
  padding: 12px;
  background: #f8fafc;
  border: 1px solid #e5e7eb;
  border-radius: 6px;
  font-size: 12px;
  line-height: 1.6;
  color: #334155;
  max-height: 240px;
  overflow: auto;
  white-space: pre-wrap;
  word-break: break-word;
}

.user-cell {
  display: flex;
  align-items: center;
  gap: 12px;
}

.avatar {
  width: 32px;
  height: 32px;
  background: var(--color-accent-soft);
  color: var(--color-accent-hover);
  border-radius: 50%;
  display: flex;
  align-items: center;
  justify-content: center;
  font-weight: 600;
  font-size: 14px;
}

.tag {
  display: inline-block;
  padding: 2px 8px;
  background: #f1f5f9;
  border-radius: 4px;
  font-size: 12px;
  color: #475569;
  margin-right: 4px;
}

.role-tag {
  display: inline-block;
  padding: 4px 10px;
  border-radius: 12px;
  font-size: 12px;
  font-weight: 500;
}

.role-tag.admin { background: #fee2e2; color: #dc2626; }
.role-tag.engineer { background: #dcfce7; color: #16a34a; }
.role-tag.modeler { background: #E0E7FF; color: #4338CA; }

.text-btn {
  background: none;
  border: none;
  color: #4F46E5;
  font-size: 13px;
  cursor: pointer;
  padding: 0 8px;
}

.text-btn:hover { text-decoration: underline; }
.text-danger { color: #ef4444; }

/* 角色与权限 */
.roles-sidebar {
  width: 300px;
  border-right: 1px solid #e2e8f0;
  background: #f8fafc;
  display: flex;
  flex-direction: column;
}

.role-list {
  padding: 16px;
  display: flex;
  flex-direction: column;
  gap: 8px;
  overflow-y: auto;
}

.role-item {
  display: flex;
  align-items: center;
  gap: 12px;
  padding: 12px;
  background: #fff;
  border: 1px solid #e2e8f0;
  border-radius: 8px;
  cursor: pointer;
  transition: all 0.2s;
}

.role-item:hover {
  border-color: #C7D2FE;
  box-shadow: 0 2px 4px rgba(0,0,0,0.02);
}

.role-item.active {
  border-color: #4F46E5;
  background: #EEF2FF;
}

.role-icon {
  font-size: 24px;
}

.role-info h4 {
  margin: 0 0 4px;
  font-size: 14px;
  font-weight: 600;
  color: #1e293b;
}

.role-info span {
  font-size: 12px;
  color: #64748b;
}

.permissions-main {
  flex: 1;
  background: #fff;
  display: flex;
  flex-direction: column;
}

.permissions-header {
  padding: 24px;
  border-bottom: 1px solid #e2e8f0;
}

.title-wrap {
  display: flex;
  align-items: center;
  gap: 12px;
  margin-bottom: 8px;
}

.title-wrap h3 {
  margin: 0;
  font-size: 20px;
  color: #1e293b;
}

.level-badge {
  padding: 2px 8px;
  background: #f1f5f9;
  border-radius: 4px;
  font-size: 12px;
  color: #475569;
  font-weight: 600;
}

.role-desc {
  margin: 0;
  font-size: 14px;
  color: #64748b;
}

.permissions-body {
  padding: 24px;
  overflow-y: auto;
}

.permissions-body h4 {
  margin: 0 0 20px;
  font-size: 16px;
  color: #1e293b;
}

.perm-group {
  margin-bottom: 24px;
  border: 1px solid #e2e8f0;
  border-radius: 8px;
  overflow: hidden;
}

.perm-group-header {
  padding: 12px 16px;
  background: #f8fafc;
  border-bottom: 1px solid #e2e8f0;
  font-weight: 600;
}

.perm-items {
  padding: 16px;
  display: grid;
  grid-template-columns: repeat(3, 1fr);
  gap: 16px;
}

.checkbox-label {
  display: flex;
  align-items: center;
  gap: 8px;
  font-size: 14px;
  color: #334155;
  cursor: pointer;
}

.checkbox-label input {
  width: 16px;
  height: 16px;
  accent-color: #4F46E5;
}

.action-btn {
  width: 32px;
  height: 32px;
  display: flex;
  align-items: center;
  justify-content: center;
  border: 1px solid #e2e8f0;
  background: #ffffff;
  border-radius: 8px;
  cursor: pointer;
  color: #64748b;
  transition: all 0.2s ease;
}

.action-btn:hover {
  border-color: #4F46E5;
  color: #4338CA;
  background: #EEF2FF;
  transform: translateY(-2px);
}

.status-tag {
  font-size: 12px;
  padding: 4px 10px;
  border-radius: 6px;
  font-weight: 500;
}

.status-tag.enabled {
  background: #dcfce7;
  color: #16a34a;
}

.status-tag.disabled {
  background: #f1f5f9;
  color: #64748b;
}

.modal-window {
  background: #fff;
  width: 520px;
  border-radius: 12px;
  box-shadow: 0 8px 24px rgba(0,0,0,0.15);
  display: flex;
  flex-direction: column;
  position: relative;
  z-index: 1001;
  max-height: 90vh;
}

.modal-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 20px;
  border-bottom: 1px solid #e2e8f0;
}

.modal-header h3 {
  font-size: 16px;
  font-weight: 600;
  margin: 0;
}

.close-btn {
  width: 32px;
  height: 32px;
  display: flex;
  align-items: center;
  justify-content: center;
  border: none;
  background: none;
  color: #64748b;
  cursor: pointer;
  border-radius: 8px;
  transition: all 0.2s;
}

.close-btn:hover {
  background: #f1f5f9;
  color: #1e293b;
}

.modal-body {
  padding: 20px;
}

.form-group {
  margin-bottom: 16px;
}

.form-label {
  display: block;
  font-size: 14px;
  font-weight: 500;
  color: #475569;
  margin-bottom: 8px;
}

.input {
  width: 100%;
  padding: 10px 14px;
  border: 1px solid #cbd5e1;
  border-radius: 8px;
  font-size: 14px;
  color: #1e293b;
  transition: all 0.3s;
}

.input:focus {
  outline: none;
  border-color: #4F46E5;
  box-shadow: 0 0 0 3px rgba(79, 70, 229, 0.12);
}

.input:disabled {
  opacity: 0.5;
  cursor: not-allowed;
}

.modal-footer {
  display: flex;
  gap: 12px;
  justify-content: flex-end;
  padding: 20px;
  border-top: 1px solid #e2e8f0;
}

/* New RBAC UI enhancements */
.role-meta {
  display: flex;
  align-items: center;
  gap: 6px;
  margin-top: 4px;
}

.user-count {
  font-size: 12px;
  color: #94a3b8;
}

.system-tag {
  font-size: 11px;
  padding: 1px 6px;
  background: #fef3c7;
  color: #d97706;
  border-radius: 4px;
}

.level-badge {
  display: inline-block;
  padding: 2px 8px;
  background: #f1f5f9;
  border-radius: 4px;
  font-size: 12px;
  color: #475569;
  font-weight: 600;
}

.perm-name {
  font-size: 13px;
}

.perm-code {
  font-size: 11px;
  color: #94a3b8;
  margin-left: 4px;
}

.perm-item {
  display: flex;
  align-items: flex-start;
}

.node-actions {
  display: none;
  margin-left: auto;
  gap: 4px;
}

.action-icon-btn {
  width: 20px;
  height: 20px;
  display: flex;
  align-items: center;
  justify-content: center;
  border: none;
  background: none;
  cursor: pointer;
  color: #94a3b8;
  border-radius: 4px;
  transition: all 0.2s;
}

.action-icon-btn:hover {
  background: #f1f5f9;
  color: #475569;
}

.action-icon-btn.danger:hover {
  background: #fee2e2;
  color: #dc2626;
}

.child-node {
  justify-content: flex-start;
}

.child-node .tree-text {
  flex: 0;
}

.child-node:hover .node-actions {
  display: flex;
}

.empty-state {
  text-align: center;
  padding: 40px 20px;
  color: #94a3b8;
  font-size: 14px;
}

.loading-state {
  text-align: center;
  padding: 24px;
  color: #64748b;
  font-size: 14px;
}

</style>

<style scoped>
/* 用户 2026-09-30：**右栏标签形态下内容要铺满整个 TAB**。
   原来 `.page-layout` 是两列网格（左侧配置导航 240px + 内容列），
   作为右栏标签时导航被我隐藏了，但那 240px 的列定义还在 → 内容被挤到剩下的列里
   （实测：右栏 720px，而 .settings-content 只有 240px、可见分区 192px，右半边全空）。
   这里在嵌入形态下去掉网格分列，让内容占满。 */
/* 关键：右栏内容区是 flex 行，本页默认 `flex: 0 1 auto` → 主轴上不拉伸，
   宽度取成"内容固有宽度"（实测只有 391px，右半边空着）。嵌入形态必须占满主轴。 */
.system-settings-page.is-embedded {
  flex: 1 1 auto;
  width: 100%;
  min-width: 0;
}
.system-settings-page.is-embedded .page-layout {
  display: block;
  grid-template-columns: none;
}
.system-settings-page.is-embedded .settings-content {
  width: 100%;
  max-width: none;
  min-width: 0;
}
/* 分区内部常见的定宽/最大宽度在窄栏里也要放开（原整页版式里给过的 max-width 会留出空白）。 */
/* 用户 2026-09-30：嵌入窄栏后**表格被挤扁**（插件管理的「状态」列文字竖排、扩展点列溢出被截）。
   处理：表格容器可横向滚动 + 单元格不换行，保证列宽按内容取，宁横滚不竖排。 */
.system-settings-page.is-embedded .ant-table-wrapper,
.system-settings-page.is-embedded .ant-table-content,
.system-settings-page.is-embedded .ant-table-body {
  overflow-x: auto;
}
.system-settings-page.is-embedded .ant-table-cell {
  white-space: nowrap;
}
/* 嵌入形态统一内边距（原来各分区自带的 padding 不一致：0 / 8px 4px / 24px）。 */
.system-settings-page.is-embedded .settings-content > * {
  padding-left: 24px;
  padding-right: 24px;
  box-sizing: border-box;
}
.system-settings-page.is-embedded .settings-panel,
.system-settings-page.is-embedded .plugin-panel,
.system-settings-page.is-embedded .integration-panel,
.system-settings-page.is-embedded .rbac-panel {
  width: 100%;
  max-width: none;
  min-width: 0;
}
</style>



<style scoped>
/* 用户 2026-09-30：组织与权限在右栏的三个排版问题（截图确认）——
   ①白色卡片上下内边距为 0 → 内容顶到卡片上边；②「N 位用户」统计条被挤成竖排；
   ③表格列被挤（状态列「活跃/已停用」竖排、时间列被截）。 */
/* ① 嵌入形态统一上下内边距（原来只设了左右 24px） */
.system-settings-page.is-embedded .settings-content > * {
  padding-top: 20px;
  padding-bottom: 20px;
}
/* ② 统计条与筛选行允许换行，避免窄栏里把「9 位用户」挤成竖排 */
.system-settings-page.is-embedded .panel-body,
.system-settings-page.is-embedded .rbac-body { min-width: 0; }
.system-settings-page.is-embedded .rbac-toolbar,
.system-settings-page.is-embedded .list-toolbar,
.system-settings-page.is-embedded .table-toolbar {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
}
.system-settings-page.is-embedded .user-count,
.system-settings-page.is-embedded .count-text,
.system-settings-page.is-embedded .stat-text { white-space: nowrap; }
/* ③ 表格：容器内横向滚动 + 单元格不换行（宁横滚不竖排） */
.system-settings-page.is-embedded :deep(.ant-table-wrapper),
.system-settings-page.is-embedded :deep(.ant-table-content),
.system-settings-page.is-embedded :deep(.ant-table-body) { overflow-x: auto; }
.system-settings-page.is-embedded :deep(.ant-table-thead > tr > th),
.system-settings-page.is-embedded :deep(.ant-table-tbody > tr > td) {
  white-space: nowrap !important;
}
</style>

<style scoped>
/* 用户 2026-09-30（**页面布局规范**，以「资料库」实测值为基准）：
   嵌入右栏的设置类页面统一四周留白 = 上 14 / 左右 16 / 下 12（= 资料库 `document-library` 的
   `padding: 14px 16px 12px` 实测值）。
   关键：**只在页面这一层给一次**，内层（.settings-content / 它的直接子元素 / .audit-panel / .panel-body）
   一律归零 —— 之前是"宿主 24 + 分区分区自己 24 + 面板 24"三层叠加，实测把表格挤到 572px（面板 720）。
   底色沿用设置区既有的 #f8fafc（浅灰底 + 白卡片）。 */
.system-settings-page.is-embedded {
  padding: 14px 16px 12px;
  background: #f8fafc;
}
.system-settings-page.is-embedded .page-layout,
.system-settings-page.is-embedded .settings-content,
.system-settings-page.is-embedded .settings-content > *,
.system-settings-page.is-embedded .settings-panel,
.system-settings-page.is-embedded .panel-body {
  /* 四周一起归零：上一版只归零了左右，上下仍留着 24px 级内边距，
     实测把 TAB 顶到距顶 72px（规范期望 ≈ 14px）。 */
  padding: 0 !important;
}
/* TAB（分段控件）与下方内容的间距统一 12px；分段控件由 …SegmentedTabs 负责尺寸与居中。 */
.system-settings-page.is-embedded .rbac-tabs-wrap {
  padding: 0 0 12px !important;
}
</style>

<style scoped>
/* 用户 2026-09-30：**让页面留白"可见"**。
   实测六个嵌入分区的内容起点都是"页面左 16 / 上 14"（留白确实生效），但分区自身背景是**白色**，
   与留白区同色 → 视觉上等于没有边距（用户反馈"参数配置没有内边距"）。
   按规范本意（浅灰底 + 白卡片）把分区做成**白卡片**：留白就看得见了，且各分区观感统一。
   ⚠️ 本规则作用于**全部**嵌入分区（组织与权限/审计/插件/参数配置/集成密钥/产品授权…），
   因此改后已逐个分区验证过（见 docs/lessons/decisions.md 同日条目）。 */
.system-settings-page.is-embedded .settings-content > * {
  background: #fff;
  border: 1px solid #eef2f7;
  border-radius: 12px;
  padding: 12px !important;
}
/* 已经自己带卡片感的面板（如 rbac/audit）保持不出现双层边框：只保留一层浅边框即可。 */
.system-settings-page.is-embedded .settings-content > .settings-panel { box-shadow: none; }
</style>



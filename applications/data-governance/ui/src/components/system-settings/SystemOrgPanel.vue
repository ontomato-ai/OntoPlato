<script setup>
import { computed } from 'vue'
import DepartmentPanel from '@/components/system-settings/org/DepartmentPanel.vue'
import RolePermissionPanel from '@/components/system-settings/org/RolePermissionPanel.vue'
import UserManagementPanel from '@/components/system-settings/org/UserManagementPanel.vue'
// 用户 2026-09-30：页签改用平台共享分段控件（资料库那一套），不再自写 .rbac-tabs 样式。
import WorkbenchSegmentedTabs from '@/views/project-workbench/components/WorkbenchSegmentedTabs.vue'
import { t } from '@/i18n'

/** 组织与权限的三个分栏（顺序即展示顺序）。 */
const rbacTabOptions = computed(() => [
  { key: 'users', label: t('用户管理') },
  { key: 'roles', label: t('角色与权限') },
  { key: 'depts', label: t('组织架构') },
])

const props = defineProps({
  rbacTab: { type: String, required: true },
  memberSearchText: { type: String, default: '' },
  userRoleFilter: { type: String, default: null },
  userStatusFilter: { type: String, default: null },
  globalRoles: { type: Array, default: () => [] },
  totalFiltered: { type: Number, default: 0 },
  loadingUsers: { type: Boolean, default: false },
  paginatedUsers: { type: Array, default: () => [] },
  pageSize: { type: Number, default: 10 },
  currentPage: { type: Number, default: 1 },
  pageStart: { type: Number, default: 0 },
  pageEnd: { type: Number, default: 0 },
  selectedUserForBindings: { type: Object, default: null },
  selectedUserRoleBindings: { type: Array, default: () => [] },
  userRoleBindingForm: { type: Object, required: true },
  bindingScopeTypeLabel: { type: String, default: '' },
  bindingScopeNeedsId: { type: Boolean, default: false },
  canManageUsers: { type: Boolean, default: false },
  // 用户 2026-10-10：解锁是独立权限点（安全管理员也有），与 canManageUsers 分开传。
  canUnlockUsers: { type: Boolean, default: false },
  canManageRoles: { type: Boolean, default: false },
  canManageDepartments: { type: Boolean, default: false },
  roleLevelSummary: { type: Array, default: () => [] },
  groupedRoles: { type: Object, default: () => ({}) },
  loadingRoles: { type: Boolean, default: false },
  selectedRole: { type: Object, default: null },
  loadingMatrix: { type: Boolean, default: false },
  matrixRoles: { type: Array, default: () => [] },
  matrixGroups: { type: Array, default: () => [] },
  loadingDepartments: { type: Boolean, default: false },
  deptSearchText: { type: String, default: '' },
  filteredDeptTree: { type: Array, default: () => [] },
  selectedDeptKeys: { type: Array, default: () => [] },
  expandedDeptKeys: { type: Array, default: () => [] },
  currentDeptNode: { type: Object, default: null },
  deptMemberSearchText: { type: String, default: '' },
  deptUserTotal: { type: Number, default: 0 },
  loadingDeptUsers: { type: Boolean, default: false },
  deptUserList: { type: Array, default: () => [] },
  getAvatarColor: { type: Function, required: true },
  formatUserRoleSummary: { type: Function, required: true },
  getUserStatusLabel: { type: Function, required: true },
  formatDate: { type: Function, required: true },
  getRoleLevelLabel: { type: Function, required: true },
  isPermCheckedForRole: { type: Function, required: true },
  getSelectedDeptParent: { type: Function, required: true },
  handleUserSearch: { type: Function, required: true },
  fetchUsers: { type: Function, required: true },
  openAddMemberModal: { type: Function, required: true },
  editMember: { type: Function, required: true },
  resetUserPassword: { type: Function, required: true },
  selectUserForRoleBindings: { type: Function, required: true },
  toggleUserActive: { type: Function, required: true },
  // 用户 2026-10-10：解锁被锁定的账号（只清锁定字段，不动密码）
  unlockUser: { type: Function, required: true },
  removeMember: { type: Function, required: true },
  submitUserRoleBinding: { type: Function, required: true },
  removeUserRoleBinding: { type: Function, required: true },
  openAddRoleModal: { type: Function, required: true },
  editRole: { type: Function, required: true },
  removeRole: { type: Function, required: true },
  togglePermission: { type: Function, required: true },
  openAddDeptModal: { type: Function, required: true },
  handleDeptSelect: { type: Function, required: true },
  openEditDeptModal: { type: Function, required: true },
  deleteDept: { type: Function, required: true },
})

const emit = defineEmits([
  'update:rbacTab',
  'update:memberSearchText',
  'update:userRoleFilter',
  'update:userStatusFilter',
  'update:currentPage',
  'update:selectedRole',
  'update:deptSearchText',
  'update:deptMemberSearchText',
])

const memberSearchTextProxy = computed({
  get: () => props.memberSearchText,
  set: (value) => emit('update:memberSearchText', value),
})

const userRoleFilterProxy = computed({
  get: () => props.userRoleFilter,
  set: (value) => emit('update:userRoleFilter', value),
})

const userStatusFilterProxy = computed({
  get: () => props.userStatusFilter,
  set: (value) => emit('update:userStatusFilter', value),
})

const currentPageProxy = computed({
  get: () => props.currentPage,
  set: (value) => emit('update:currentPage', value),
})

const deptSearchTextProxy = computed({
  get: () => props.deptSearchText,
  set: (value) => emit('update:deptSearchText', value),
})

const deptMemberSearchTextProxy = computed({
  get: () => props.deptMemberSearchText,
  set: (value) => emit('update:deptMemberSearchText', value),
})

function changeRbacTab(tab) {
  emit('update:rbacTab', tab)
}

</script>

<template>
  <div
    class="settings-panel rbac-panel"
    style="border: 0;"
  >
    <div class="panel-body rbac-body">
      <!-- 用户 2026-09-30：**统一走平台共享分段控件**（WorkbenchSegmentedTabs，即资料库那一套），
           不再自写 .rbac-tabs/.rbac-tab；外层包一层让页签**居中**。
           （「注册邀请」页签已移除 —— 邀请用户是用户菜单「用户与组织」下的独立入口。） -->
      <div class="rbac-tabs-wrap">
        <WorkbenchSegmentedTabs
          :options="rbacTabOptions"
          :model-value="rbacTab"
          :aria-label="$t('组织与权限分栏')"
          @update:model-value="changeRbacTab"
        />
      </div>

      <UserManagementPanel
        v-if="rbacTab === 'users'"
        :member-search-text="memberSearchTextProxy"
        :user-role-filter="userRoleFilterProxy"
        :user-status-filter="userStatusFilterProxy"
        :global-roles="globalRoles"
        :total-filtered="totalFiltered"
        :loading-users="loadingUsers"
        :paginated-users="paginatedUsers"
        :page-size="pageSize"
        :current-page="currentPageProxy"
        :page-start="pageStart"
        :page-end="pageEnd"
        :selected-user-for-bindings="selectedUserForBindings"
        :selected-user-role-bindings="selectedUserRoleBindings"
        :user-role-binding-form="userRoleBindingForm"
        :binding-scope-type-label="bindingScopeTypeLabel"
        :binding-scope-needs-id="bindingScopeNeedsId"
        :can-manage-users="canManageUsers"
        :get-avatar-color="getAvatarColor"
        :format-user-role-summary="formatUserRoleSummary"
        :get-user-status-label="getUserStatusLabel"
        :format-date="formatDate"
        :get-role-level-label="getRoleLevelLabel"
        :handle-user-search="handleUserSearch"
        :fetch-users="fetchUsers"
        :open-add-member-modal="openAddMemberModal"
        :edit-member="editMember"
        :reset-user-password="resetUserPassword"
        :select-user-for-role-bindings="selectUserForRoleBindings"
        :toggle-user-active="toggleUserActive"
        :unlock-user="unlockUser"
        :can-unlock-users="canUnlockUsers"
        :remove-member="removeMember"
        :submit-user-role-binding="submitUserRoleBinding"
        :remove-user-role-binding="removeUserRoleBinding"
        @update:member-search-text="memberSearchTextProxy = $event"
        @update:user-role-filter="userRoleFilterProxy = $event"
        @update:user-status-filter="userStatusFilterProxy = $event"
        @update:current-page="currentPageProxy = $event"
      />

      <RolePermissionPanel
        v-if="rbacTab === 'roles'"
        :role-level-summary="roleLevelSummary"
        :grouped-roles="groupedRoles"
        :loading-roles="loadingRoles"
        :selected-role="selectedRole"
        :loading-matrix="loadingMatrix"
        :matrix-roles="matrixRoles"
        :matrix-groups="matrixGroups"
        :can-manage-roles="canManageRoles"
        :get-role-level-label="getRoleLevelLabel"
        :is-perm-checked-for-role="isPermCheckedForRole"
        :open-add-role-modal="openAddRoleModal"
        :edit-role="editRole"
        :remove-role="removeRole"
        :toggle-permission="togglePermission"
        @update:selected-role="emit('update:selectedRole', $event)"
      />

      <DepartmentPanel
        v-if="rbacTab === 'depts'"
        :loading-departments="loadingDepartments"
        :dept-search-text="deptSearchTextProxy"
        :filtered-dept-tree="filteredDeptTree"
        :selected-dept-keys="selectedDeptKeys"
        :expanded-dept-keys="expandedDeptKeys"
        :current-dept-node="currentDeptNode"
        :dept-member-search-text="deptMemberSearchTextProxy"
        :dept-user-total="deptUserTotal"
        :loading-dept-users="loadingDeptUsers"
        :dept-user-list="deptUserList"
        :can-manage-departments="canManageDepartments"
        :get-selected-dept-parent="getSelectedDeptParent"
        :open-add-dept-modal="openAddDeptModal"
        :handle-dept-select="handleDeptSelect"
        :open-edit-dept-modal="openEditDeptModal"
        :delete-dept="deleteDept"
        @update:dept-search-text="deptSearchTextProxy = $event"
        @update:dept-member-search-text="deptMemberSearchTextProxy = $event"
      />
      <!-- 用户 2026-09-30：原来这里按 rbacTab === 'registration-invites' 渲染 TrainingInvitePanel，
           现已移除（邀请用户移到用户菜单「用户与组织」组，作为独立右栏标签）。 -->
    </div>
  </div>
</template>

<style scoped>
.rbac-panel {
  display: flex;
  flex-direction: column;
  height: 100%;
  border: 0;
  box-shadow: 0 16px 40px rgba(15, 23, 42, .05);
}

.rbac-body {
  flex: 1;
  display: flex;
  flex-direction: column;
  padding: 0;
  overflow-y: auto;
  overflow-x: hidden;
}

/* 用户 2026-09-30：原来的 .rbac-tabs / .rbac-tab **自写样式已删除** ——
   页签统一改用平台共享组件 `WorkbenchSegmentedTabs`（即「资料库」来源筛选抽出来的那一套：
   浅灰轨道 + 白色选中胶囊），只保留外层"居中"包装（见文件末尾）。 */
</style>

<style scoped>
/* 用户 2026-09-30：**组织与权限的页签统一走平台共享分段控件**
   （`WorkbenchSegmentedTabs` —— 就是从「资料库」来源筛选抽出来的那一套：浅灰轨道 + 白色选中胶囊 + 数量角标），
   不再自写 .rbac-tabs/.rbac-tab；并按用户要求让这排页签**居中**。
   规范事实源：`src/views/project-workbench/components/WorkbenchSegmentedTabs.vue`。 */
.rbac-tabs-wrap {
  display: flex;
  justify-content: center;
  padding: 14px 24px 10px;
}
</style>




<script setup>
import { computed } from 'vue'
import {
  CheckCircleOutlined,
  DeleteOutlined,
  KeyOutlined,
  MoreOutlined,
  StopOutlined,
  UnlockOutlined,
} from '@ant-design/icons-vue'
import { t } from '@/i18n'

const props = defineProps({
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
  // 用户 2026-10-10：解锁是**独立权限点**（安全管理员也有），与 canManageUsers 分开判。
  canUnlockUsers: { type: Boolean, default: false },
  getAvatarColor: { type: Function, required: true },
  formatUserRoleSummary: { type: Function, required: true },
  getUserStatusLabel: { type: Function, required: true },
  formatDate: { type: Function, required: true },
  getRoleLevelLabel: { type: Function, required: true },
  handleUserSearch: { type: Function, required: true },
  fetchUsers: { type: Function, required: true },
  openAddMemberModal: { type: Function, required: true },
  editMember: { type: Function, required: true },
  resetUserPassword: { type: Function, required: true },
  selectUserForRoleBindings: { type: Function, required: true },
  toggleUserActive: { type: Function, required: true },
  // 用户 2026-10-10：解锁被锁定的账号（只清登录失败计数与锁定截止时间）
  unlockUser: { type: Function, required: true },
  removeMember: { type: Function, required: true },
  submitUserRoleBinding: { type: Function, required: true },
  removeUserRoleBinding: { type: Function, required: true },
})

const emit = defineEmits([
  'update:memberSearchText',
  'update:userRoleFilter',
  'update:userStatusFilter',
  'update:currentPage',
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

function handlePageChange(page) {
  currentPageProxy.value = page
  props.fetchUsers()
}
</script>

<template>
  <div class="rbac-view users-view">
    <div class="users-toolbar">
      <div class="toolbar-left">
        <div class="search-box">
          <svg
            width="14"
            height="14"
            viewBox="0 0 24 24"
            fill="none"
            stroke="currentColor"
            stroke-width="2"
          >
            <circle
              cx="11"
              cy="11"
              r="8"
            />
            <line
              x1="21"
              y1="21"
              x2="16.65"
              y2="16.65"
            />
          </svg>
          <a-input
            v-model:value="memberSearchTextProxy"
            :placeholder="$t('搜索用户姓名、账号...')"
            style="border: none; background: transparent; box-shadow: none; width: 200px;"
            allow-clear
            @change="handleUserSearch"
          />
        </div>
        <a-select
          v-model:value="userRoleFilterProxy"
          :placeholder="$t('全部角色')"
          style="width: 120px"
          allow-clear
          @change="fetchUsers"
        >
          <a-select-option
            v-for="role in globalRoles"
            :key="role.code"
            :value="role.code"
          >
            {{ role.name }}
          </a-select-option>
        </a-select>
        <a-select
          v-model:value="userStatusFilterProxy"
          :placeholder="$t('全部状态')"
          style="width: 96px"
          allow-clear
          @change="fetchUsers"
        >
          <!-- 用户 2026-10-10：补上「已锁定」—— 原来只有 活跃/已停用，被锁的账号根本筛不出来。
               值改成**账号状态**（后端 `status` 参数，服务端过滤），不再是 is_active 的布尔。 -->
          <a-select-option value="active"> {{ $t('活跃') }} </a-select-option>
          <a-select-option value="locked"> {{ $t('已锁定') }} </a-select-option>
          <a-select-option value="disabled"> {{ $t('已停用') }} </a-select-option>
        </a-select>
      </div>
      <div class="toolbar-right">
        <span class="count-label">{{ $t('\u007b0\u007d 位用户', [totalFiltered]) }}</span>
        <a-button
          type="primary"
          :disabled="!canManageUsers"
          @click="openAddMemberModal"
        > {{ $t('添加用户') }} </a-button>
      </div>
    </div>

    <div class="users-table-wrap">
      <table
        v-if="!loadingUsers && paginatedUsers.length"
        class="data-table"
      >
        <thead>
          <tr>
            <th>{{ $t('用户') }}</th>
            <th>{{ $t('角色') }}</th>
            <th>{{ $t('部门') }}</th>
            <th>{{ $t('来源') }}</th>
            <th>{{ $t('状态') }}</th>
            <th>{{ $t('加入时间') }}</th>
            <th style="width: 88px"> {{ $t('操作') }} </th>
          </tr>
        </thead>
        <tbody>
          <tr
            v-for="user in paginatedUsers"
            :key="user.id"
          >
            <td>
              <div class="user-cell">
                <div
                  class="user-avatar-sm"
                  :style="{ background: getAvatarColor(user.username) }"
                >
                  {{ (user.full_name || user.username || 'U').charAt(0).toUpperCase() }}
                </div>
                <div class="user-cell-info">
                  <div class="user-cell-name">
                    {{ user.full_name || user.username }}
                  </div>
                  <div class="user-cell-email">
                    {{ user.email }}
                  </div>
                </div>
              </div>
            </td>
            <td>
              <a-tag :color="user.roles?.length ? 'blue' : 'default'">
                {{ formatUserRoleSummary(user) }}
              </a-tag>
            </td>
            <td><span class="text-secondary">{{ user.department_name || '-' }}</span></td>
            <td>
              <span class="source-chip" :class="`source-chip--${user.source_type || 'manual'}`">
                {{ user.source_label || $t('手动添加') }}
              </span>
            </td>
            <td>
              <a-badge
                :status="user.is_active ? 'success' : 'default'"
                :text="getUserStatusLabel(user)"
              />
              <!-- 用户 2026-10-10：被锁的账号把「锁到什么时候」写出来 —— 只显示"已锁定"时，
                   管理员无法判断该等还是该解（用户反馈"也看不到被锁定的用户"）。
                   列宽只有 96px，所以这里只放"HH:mm 解锁"，完整时间（含日期）走 title。 -->
              <div
                v-if="user.status === 'locked' && user.locked_until"
                class="status-sub"
                :title="$t('锁定到 {0}；到期后本人登录会自动解除', [formatDate(user.locked_until)])"
              >
                {{ $t('{0} 解锁', [formatDate(user.locked_until).split(' ').pop()]) }}
              </div>
            </td>
            <td><span class="text-secondary">{{ formatDate(user.created_at) }}</span></td>
            <td>
              <div class="row-actions">
                <a-button
                  type="text"
                  size="small"
                  :disabled="!canManageUsers"
                  @click="editMember(user)"
                > {{ $t('编辑') }} </a-button>
                <a-dropdown
                  :trigger="['click']"
                  :disabled="!canManageUsers && !canUnlockUsers"
                >
                  <a-tooltip :title="$t('更多用户操作')">
                    <a-button
                      type="text"
                      size="small"
                      :aria-label="$t('更多用户操作')"
                      :disabled="!canManageUsers && !canUnlockUsers"
                    >
                      <MoreOutlined />
                    </a-button>
                  </a-tooltip>
                  <template #overlay>
                    <a-menu>
                      <!-- 用户 2026-10-10：**解锁**是独立权限点（安全管理员也有），所以它单独判权限，
                           不跟下面的管理动作共用一个 disabled。 -->
                      <a-menu-item
                        v-if="user.status === 'locked'"
                        :disabled="!canUnlockUsers"
                        @click="unlockUser(user)"
                      >
                        <UnlockOutlined /> {{ $t('解锁账号') }} </a-menu-item>
                      <a-menu-item
                        :disabled="!canManageUsers"
                        @click="resetUserPassword(user)"
                      >
                        <KeyOutlined /> {{ $t('重置密码') }} </a-menu-item>
                      <a-menu-item
                        :disabled="!canManageUsers"
                        @click="toggleUserActive(user)"
                      >
                        <StopOutlined v-if="user.is_active" />
                        <CheckCircleOutlined v-else />
                        {{ user.is_active ? $t('停用用户') : $t('激活用户') }}
                      </a-menu-item>
                      <a-menu-divider />
                      <a-menu-item
                        danger
                        :disabled="!canManageUsers"
                        @click="removeMember(user)"
                      >
                        <DeleteOutlined /> {{ $t('删除用户') }} </a-menu-item>
                    </a-menu>
                  </template>
                </a-dropdown>
              </div>
            </td>
          </tr>
        </tbody>
      </table>
      <div
        v-else-if="loadingUsers"
        class="table-loading"
      >
        <a-spin /> {{ $t('加载中...') }} </div>
      <div
        v-else
        class="table-empty"
      >
        <svg
          width="40"
          height="40"
          viewBox="0 0 24 24"
          fill="none"
          stroke="currentColor"
          stroke-width="1.5"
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
        <p>{{ $t('暂无匹配的用户') }}</p>
      </div>
    </div>

    <div
      v-if="totalFiltered > 0"
      class="table-footer"
    >
      <span class="page-info">{{ $t('显示 \u007b0\u007d - \u007b1\u007d，共 \u007b2\u007d 位', [pageStart, pageEnd, totalFiltered]) }}</span>
      <a-pagination
        v-model:current="currentPageProxy"
        :page-size="pageSize"
        :total="totalFiltered"
        size="small"
        show-quick-jumper
        :show-size-changer="true"
        :page-size-options="['10', '20', '50', '100']"
        @change="handlePageChange"
      />
    </div>
  </div>
</template>

<style scoped>
.users-view {
  display: flex;
  flex-direction: column;
  flex: 1;
  overflow: hidden;
  padding-top: 20px;
}

.users-toolbar,
.toolbar-left,
.toolbar-right,
.row-actions,
.perm-matrix-tags,
.toolbar-actions {
  display: flex;
  align-items: center;
  gap: 8px;
}

.users-toolbar {
  justify-content: space-between;
  padding: 12px 20px;
  background: #fff;
  border-bottom: 1px solid #f1f5f9;
  flex-shrink: 0;
  gap: 12px;
}

.count-label,
.page-info,
.text-secondary {
  font-size: 13px;
  color: #64748b;
}

/* 用户 2026-10-10：状态列里「已锁定」下面那行「HH:mm 自动解锁」——
   小一号、更浅，只作补充信息，不做第二主角。 */
.status-sub {
  margin-top: 2px;
  color: #94a3b8;
  font-size: 11.5px;
  line-height: 16px;
  white-space: nowrap;
}

.search-box {
  display: flex;
  align-items: center;
  gap: 6px;
  background: #f8fafc;
  border: 1px solid #e2e8f0;
  border-radius: 6px;
  padding: 0 10px;
  height: 32px;
  transition: border-color 0.2s;
}

.search-box:focus-within {
  border-color: #4f46e5;
}

.search-box svg {
  color: #94a3b8;
  flex-shrink: 0;
}

.users-table-wrap {
  flex: 1;
  overflow-y: auto;
  padding: 0 20px;
}

.data-table {
  width: 100%;
  border-collapse: collapse;
}

.data-table thead tr {
  position: sticky;
  top: 0;
  background: #f8fafc;
  z-index: 1;
}

.data-table th {
  padding: 10px 12px;
  text-align: left;
  font-size: 12px;
  font-weight: 600;
  color: #64748b;
  border-bottom: 1px solid #e2e8f0;
  white-space: nowrap;
}

.data-table td {
  padding: 12px;
  border-bottom: 1px solid #f1f5f9;
  font-size: 13px;
  color: #334155;
  vertical-align: middle;
}

.data-table tr:hover td {
  background: #fafbfc;
}

.data-table tr:last-child td {
  border-bottom: none;
}

.user-cell {
  display: flex;
  align-items: center;
  gap: 10px;
}

.user-avatar-sm {
  width: 32px;
  height: 32px;
  border-radius: 50%;
  display: flex;
  align-items: center;
  justify-content: center;
  font-size: 13px;
  font-weight: 600;
  color: #fff;
  flex-shrink: 0;
}

.user-cell-name {
  font-weight: 500;
  color: #1e293b;
  font-size: 13px;
}

.user-cell-email {
  font-size: 12px;
  color: #94a3b8;
}

.source-chip {
  display: inline-flex;
  align-items: center;
  height: 22px;
  padding: 0 8px;
  border-radius: 999px;
  border: 1px solid #e2e8f0;
  background: #f8fafc;
  color: #64748b;
  font-size: 12px;
  font-weight: 600;
  white-space: nowrap;
}

.source-chip--registration_invite {
  border-color: #bfdbfe;
  background: #eff6ff;
  color: #2563eb;
}

.source-chip--builtin {
  border-color: #ddd6fe;
  background: #f5f3ff;
  color: #6d28d9;
}

.table-empty,
.table-loading {
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 10px;
  padding: 60px 0;
  color: #94a3b8;
  font-size: 14px;
}

.table-empty svg {
  color: #cbd5e1;
}

.table-footer {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 10px 20px;
  border-top: 1px solid #f1f5f9;
  background: #fff;
  flex-shrink: 0;
}

.perm-matrix-panel {
  display: flex;
  flex-direction: column;
  flex: 1;
  overflow: hidden;
  min-width: 0;
  background: #fff;
  border: 1px solid #e2e8f0;
  border-radius: 14px;
}

.perm-matrix-header {
  display: flex;
  justify-content: space-between;
  align-items: flex-start;
  padding: 16px 20px 12px;
  border-bottom: 1px solid #f1f5f9;
  flex-shrink: 0;
}

.perm-matrix-title h3 {
  margin: 0 0 6px;
  font-size: 16px;
  font-weight: 600;
  color: #1e293b;
}

.perm-matrix-desc {
  font-size: 13px;
  color: #64748b;
  margin: 0 20px 16px;
  padding: 0 0 16px;
  border-bottom: 1px solid #f8fafc;
}

.level-chip,
.role-user-count-chip {
  display: inline-flex;
  align-items: center;
  padding: 1px 6px;
  border-radius: 10px;
  font-size: 11px;
  font-weight: 500;
}

.level-chip {
  background: #eef2ff;
  color: #4f46e5;
}

.role-user-count-chip {
  background: #eff6ff;
  color: #2563eb;
}

.empty-cell {
  text-align: center !important;
  color: #94a3b8 !important;
  padding: 40px !important;
}
</style>

<style scoped>
/* 用户 2026-09-30（**窄栏表格规范**，与审计表格同一配方）：
   720px 右栏里 7 列会被挤到折行（实测「状态」的"活跃"折两行、「部门」表头竖排、「加入时间」折行）。
   做法：`table-layout: fixed`（让声明列宽成为权威）+ 关键列/标签不换行 + 弹性列让宽。
   分页统一为 antd `a-pagination`（全站标准），并右对齐。 */
.users-table-wrap .data-table {
  table-layout: fixed;
  width: 100%;
}
.users-table-wrap .data-table th,
.users-table-wrap .data-table td { padding: 10px 12px; }
/* 列宽：① 用户=弹性 ② 角色 ③ 部门 ④ 来源 ⑤ 状态 ⑥ 加入时间 ⑦ 操作
   用户 2026-10-10：⑤ 状态从 76 → **104**，其余各让几像素 —— 锁定行要在这一列里放下
   「已锁定」+ 第二行「22:50 解锁」；原来 76px 连「已锁定」都被截成「已锁定…」。 */
.users-table-wrap .data-table th:nth-child(1),
.users-table-wrap .data-table td:nth-child(1) { width: auto; min-width: 128px; }
.users-table-wrap .data-table th:nth-child(2),
.users-table-wrap .data-table td:nth-child(2) { width: 88px; }
.users-table-wrap .data-table th:nth-child(3),
.users-table-wrap .data-table td:nth-child(3) { width: 60px; }
.users-table-wrap .data-table th:nth-child(4),
.users-table-wrap .data-table td:nth-child(4) { width: 92px; }
.users-table-wrap .data-table th:nth-child(5),
.users-table-wrap .data-table td:nth-child(5) { width: 104px; }
.users-table-wrap .data-table th:nth-child(6),
.users-table-wrap .data-table td:nth-child(6) { width: 94px; }
.users-table-wrap .data-table th:nth-child(7),
.users-table-wrap .data-table td:nth-child(7) { width: 62px; }
/* 单元格统一不换行（过长省略），表头与状态标签也不折行 */
.users-table-wrap .data-table th { white-space: nowrap; }
.users-table-wrap .data-table td {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.users-table-wrap .data-table td .tag,
.users-table-wrap .data-table td [class*="tag"],
.users-table-wrap .data-table td [class*="status"] { white-space: nowrap; }
/* 分页与统计同一行、右对齐 */
.users-table-wrap .table-footer {
  display: flex;
  align-items: center;
  justify-content: flex-end;
  gap: 12px;
}
</style>





<script setup>
import { computed } from 'vue'
import { PlusOutlined, EditOutlined, DeleteOutlined } from '@ant-design/icons-vue'
import { formatAppDate } from '@/utils/time.js'
import { t } from '@/i18n'

const props = defineProps({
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
  canManageDepartments: { type: Boolean, default: false },
  getSelectedDeptParent: { type: Function, required: true },
  openAddDeptModal: { type: Function, required: true },
  handleDeptSelect: { type: Function, required: true },
  openEditDeptModal: { type: Function, required: true },
  deleteDept: { type: Function, required: true },
})

const emit = defineEmits(['update:deptSearchText', 'update:deptMemberSearchText', 'update:selectedDeptKeys'])

const deptSearchTextProxy = computed({
  get: () => props.deptSearchText,
  set: (value) => emit('update:deptSearchText', value),
})

const deptMemberSearchTextProxy = computed({
  get: () => props.deptMemberSearchText,
  set: (value) => emit('update:deptMemberSearchText', value),
})

function handleAddChild(node, event) {
  event.stopPropagation()
  // 先选中该节点
  emit('update:selectedDeptKeys', [node.key])
  props.handleDeptSelect([node.key], { node })
  // 然后打开新增弹窗
  props.openAddDeptModal()
}

function handleEdit(node, event) {
  event.stopPropagation()
  props.openEditDeptModal(node)
}

function handleDelete(node, event) {
  event.stopPropagation()
  props.deleteDept(node.id)
}
</script>

<template>
  <div class="rbac-view depts-view">
    <div class="depts-sidebar">
      <div class="depts-sidebar-header">
        <span class="sidebar-title">{{ $t('组织架构') }}</span>
        <button
          v-if="canManageDepartments"
          type="button"
          class="dept-add-primary"
          @click="openAddDeptModal"
        >
          <PlusOutlined /> {{ $t('新增组织') }} </button>
      </div>
      <div class="org-search">
        <a-input
          v-model:value="deptSearchTextProxy"
          :placeholder="$t('搜索部门名称')"
          allow-clear
        />
      </div>
      <div
        v-if="!loadingDepartments"
        class="dept-tree-wrap"
      >
        <a-tree
          class="dept-ant-tree"
          :tree-data="filteredDeptTree"
          :selected-keys="selectedDeptKeys"
          :expanded-keys="expandedDeptKeys"
          block-node
          @select="handleDeptSelect"
        >
          <template #title="node">
            <div class="dept-tree-title">
              <span class="dept-tree-title-text">{{ node.name }}</span>
              <span
                v-if="node.member_count"
                class="dept-node-count"
              >{{ $t('\u007b0\u007d人', [node.member_count]) }}</span>
              <div
                v-if="canManageDepartments"
                class="dept-node-actions"
              >
                <a-button
                  type="text"
                  size="small"
                  class="action-btn"
                  @click="(e) => handleAddChild(node, e)"
                >
                  <PlusOutlined />
                </a-button>
                <a-button
                  type="text"
                  size="small"
                  class="action-btn"
                  @click="(e) => handleEdit(node, e)"
                >
                  <EditOutlined />
                </a-button>
                <a-button
                  v-if="node.code !== 'root'"
                  type="text"
                  size="small"
                  danger
                  class="action-btn"
                  @click="(e) => handleDelete(node, e)"
                >
                  <DeleteOutlined />
                </a-button>
              </div>
            </div>
          </template>
        </a-tree>
        <div
          v-if="filteredDeptTree.length === 0"
          class="dept-empty"
        > {{ $t('暂无部门数据') }} </div>
      </div>
      <div
        v-else
        class="roles-loading"
      > {{ $t('加载中...') }} </div>
    </div>

    <div
      v-if="currentDeptNode"
      class="dept-detail-panel"
    >
      <!-- 基础信息 -->
      <div class="detail-section">
        <h4 class="section-title"> {{ $t('部门：\u007b0\u007d', [currentDeptNode.name]) }}
        </h4>
        <div class="info-list">
          <div class="info-item">
            <span class="info-label">{{ $t('部门编码') }}</span>
            <span class="info-value">{{ currentDeptNode.code || '-' }}</span>
          </div>
          <div class="info-item">
            <span class="info-label">{{ $t('上级部门') }}</span>
            <span class="info-value">{{ getSelectedDeptParent() }}</span>
          </div>
          <div class="info-item">
            <span class="info-label">{{ $t('负责人') }}</span>
            <span class="info-value">{{ currentDeptNode.leader_name || $t('未设置') }}</span>
          </div>
          <div class="info-item">
            <span class="info-label">{{ $t('成员数量') }}</span>
            <span class="info-value">{{ $t('\u007b0\u007d 人', [currentDeptNode.member_count || 0]) }}</span>
          </div>
          <div class="info-item">
            <span class="info-label">{{ $t('创建时间') }}</span>
            <span class="info-value">{{ currentDeptNode.created_at ? formatAppDate(currentDeptNode.created_at) : '-' }}</span>
          </div>
          <div class="info-item">
            <span class="info-label">{{ $t('部门说明') }}</span>
            <span class="info-value">{{ currentDeptNode.description || $t('暂无说明') }}</span>
          </div>
        </div>
      </div>

      <!-- 部门成员 -->
      <div class="detail-section">
        <div class="section-header">
          <h4 class="section-title"> {{ $t('部门成员 (\u007b0\u007d)', [deptUserTotal]) }} </h4>
          <a-input
            v-model:value="deptMemberSearchTextProxy"
            :placeholder="$t('搜索姓名、账号')"
            allow-clear
            style="width: 200px"
          />
        </div>
        <div
          v-if="loadingDeptUsers"
          class="roles-loading"
        > {{ $t('加载中...') }} </div>
        <table
          v-else-if="deptUserList.length"
          class="data-table"
        >
          <thead>
            <tr>
              <th>{{ $t('姓名') }}</th>
              <th>{{ $t('账号') }}</th>
              <th>{{ $t('邮箱') }}</th>
              <th>{{ $t('系统角色') }}</th>
              <th>{{ $t('状态') }}</th>
            </tr>
          </thead>
          <tbody>
            <tr
              v-for="user in deptUserList"
              :key="user.id"
            >
              <td>{{ user.full_name || user.username }}</td>
              <td>{{ user.username }}</td>
              <td>{{ user.email || '—' }}</td>
              <td>{{ (user.roles || []).filter(role => role.scope_type === 'system').map(role => role.role_name).join('、') || '—' }}</td>
              <td>
                <span :class="user.is_active ? 'status-active' : 'status-inactive'">
                  {{ user.is_active ? $t('启用') : $t('停用') }}
                </span>
              </td>
            </tr>
          </tbody>
        </table>
        <div
          v-else
          class="dept-empty"
        > {{ $t('当前部门下暂无用户') }} </div>
      </div>
    </div>

    <div
      v-else
      class="perm-matrix-empty"
    >
      <svg
        width="48"
        height="48"
        viewBox="0 0 24 24"
        fill="none"
        stroke="currentColor"
        stroke-width="1.5"
      >
        <path d="M3 9l9-7 9 7v11a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z" />
        <polyline points="9 22 9 12 15 12 15 22" />
      </svg>
      <p>{{ $t('选择一个部门查看详情与成员') }}</p>
    </div>
  </div>
</template>

<style scoped>
.depts-view {
  display: flex;
  flex: 1;
  overflow: hidden;
  padding-top: 20px;
}

.depts-sidebar {
  width: 300px;
  flex-shrink: 0;
  border-right: 1px solid #e5e7eb;
  background: #fafbfc;
  display: flex;
  flex-direction: column;
  overflow: hidden;
}

.depts-sidebar-header {
  padding: 14px 16px;
  border-bottom: 1px solid #e5e7eb;
  flex-shrink: 0;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
}

.sidebar-title {
  font-size: 14px;
  font-weight: 600;
  color: #1f2937;
}

.dept-add-primary {
  height: 28px;
  display: inline-flex;
  align-items: center;
  gap: 4px;
  padding: 0 9px;
  border: 1px solid #c7d2fe;
  border-radius: 8px;
  background: #eef2ff;
  color: #4f46e5;
  cursor: pointer;
  font-size: 12px;
  font-weight: 700;
}

.dept-add-primary:hover {
  border-color: #a5b4fc;
  background: #e0e7ff;
}

.org-search {
  padding: 12px;
  border-bottom: 1px solid #e5e7eb;
}

.dept-tree-wrap {
  flex: 1;
  overflow-y: auto;
  padding: 10px 12px 14px;
}

.dept-ant-tree {
  background: transparent;
}

.dept-tree-title {
  display: flex;
  align-items: center;
  gap: 6px;
  width: 100%;
  padding: 2px 0;
}

.dept-tree-title-text {
  flex: 1;
  font-size: 13px;
  color: #374151;
}

.dept-node-count {
  font-size: 11px;
  color: #9ca3af;
  background: #f3f4f6;
  padding: 1px 6px;
  border-radius: 8px;
}

.dept-node-actions {
  display: none;
  align-items: center;
  gap: 2px;
  margin-left: auto;
}

.dept-tree-title:hover .dept-node-actions {
  display: flex;
}

.action-btn {
  padding: 2px 6px;
  height: 22px;
  font-size: 12px;
  color: #6b7280;
}

.action-btn:hover {
  color: #4f46e5;
  background: #eef2ff;
}

.roles-loading {
  display: flex;
  align-items: center;
  justify-content: center;
  gap: 8px;
  padding: 20px;
  color: #6b7280;
  font-size: 13px;
}

.dept-empty {
  text-align: center;
  padding: 24px;
  color: #9ca3af;
  font-size: 13px;
}

.dept-detail-panel {
  flex: 1;
  overflow-y: auto;
  padding: 20px;
  display: flex;
  flex-direction: column;
  gap: 24px;
}

.detail-section {
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.section-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
}

.section-title {
  margin: 0;
  font-size: 14px;
  font-weight: 600;
  color: #1f2937;
}

.info-list {
  display: grid;
  grid-template-columns: repeat(3, 1fr);
  gap: 16px 24px;
}

.info-item {
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.info-label {
  font-size: 12px;
  color: #6b7280;
}

.info-value {
  font-size: 13px;
  color: #1f2937;
}

.data-table {
  width: 100%;
  border-collapse: collapse;
  font-size: 13px;
}

.data-table th {
  text-align: left;
  padding: 8px 12px;
  font-weight: 500;
  color: #6b7280;
  border-bottom: 1px solid #e5e7eb;
  background: #f9fafb;
}

.data-table td {
  padding: 10px 12px;
  border-bottom: 1px solid #f3f4f6;
  color: #374151;
}

.data-table tr:hover td {
  background: #f9fafb;
}

.status-active {
  color: #16a34a;
}

.status-inactive {
  color: #9ca3af;
}

.perm-matrix-empty {
  flex: 1;
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 12px;
  color: #9ca3af;
}

.perm-matrix-empty svg {
  opacity: 0.5;
}

.perm-matrix-empty p {
  margin: 0;
  font-size: 13px;
}
</style>

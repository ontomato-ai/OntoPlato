<script setup>
import { ref } from 'vue'
import { t } from '@/i18n'

const props = defineProps({
  roleLevelSummary: { type: Array, default: () => [] },
  groupedRoles: { type: Object, default: () => ({}) },
  loadingRoles: { type: Boolean, default: false },
  selectedRole: { type: Object, default: null },
  canManageRoles: { type: Boolean, default: false },
  getRoleLevelLabel: { type: Function, required: true },
  openAddRoleModal: { type: Function, required: true },
  editRole: { type: Function, required: true },
  removeRole: { type: Function, required: true },
})

const emit = defineEmits(['update:selectedRole'])

// 查看权限弹窗
const showPermModal = ref(false)
const viewingRole = ref(null)

function openPermModal(role) {
  viewingRole.value = role
  showPermModal.value = true
}

// 按模块分组权限
function getGroupedPermissions(role) {
  if (!role?.permissions?.length) return {}
  const groups = {}
  for (const perm of role.permissions) {
    const module = perm.module || '其他'
    if (!groups[module]) groups[module] = []
    groups[module].push(perm)
  }
  return groups
}
</script>

<template>
  <div class="rbac-view roles-view">
    <!-- 统计栏 -->
    <div class="stats-bar">
      <div
        v-for="item in roleLevelSummary"
        :key="item.key"
        class="stat-item"
      >
        <span class="stat-label">{{ item.label }}</span>
        <span class="stat-value">{{ item.count }}</span>
      </div>
      <div style="flex: 1" />
      <a-button
        type="primary"
        size="small"
        :disabled="!canManageRoles"
        @click="openAddRoleModal"
      > {{ $t('新建角色') }} </a-button>
    </div>

    <!-- 角色列表 -->
    <div
      v-if="loadingRoles"
      class="roles-loading"
    >
      <a-spin /> {{ $t('加载中...') }} </div>
    <div
      v-else
      class="role-sections"
    >
      <div
        v-for="item in roleLevelSummary"
        :key="item.key"
        class="role-section"
      >
        <div class="section-header">
          <span class="section-title">{{ item.label }}</span>
          <span class="section-count">{{ item.count }}</span>
        </div>
        <table class="role-table">
          <thead>
            <tr>
              <th style="width: 180px"> {{ $t('角色名称') }} </th>
              <th style="width: 280px"> {{ $t('描述') }} </th>
              <th style="width: 80px"> {{ $t('使用人数') }} </th>
              <th style="width: 80px"> {{ $t('类型') }} </th>
              <th style="width: 140px"> {{ $t('操作') }} </th>
            </tr>
          </thead>
          <tbody>
            <tr
              v-for="role in groupedRoles[item.key]"
              :key="role.id"
            >
              <td>
                <span class="role-name">{{ role.name }}</span>
              </td>
              <td>
                <span class="role-desc">{{ role.description || '-' }}</span>
              </td>
              <td>
                <span class="role-count">{{ $t('\u007b0\u007d 人', [role.user_count || 0]) }}</span>
              </td>
              <td>
                <span
                  v-if="role.is_builtin || role.is_system"
                  class="type-chip builtin"
                >{{ $t('内置') }}</span>
                <span
                  v-else
                  class="type-chip custom"
                >{{ $t('自定义') }}</span>
              </td>
              <td>
                <div class="row-actions">
                  <a-button
                    type="text"
                    size="small"
                    @click="openPermModal(role)"
                  > {{ $t('查看权限') }} </a-button>
                  <a-button
                    v-if="!(role.is_builtin || role.is_system)"
                    type="text"
                    size="small"
                    :disabled="!canManageRoles"
                    @click="editRole(role)"
                  > {{ $t('编辑') }} </a-button>
                  <a-button
                    v-if="!(role.is_builtin || role.is_system)"
                    type="text"
                    size="small"
                    danger
                    :disabled="!canManageRoles"
                    @click="removeRole(role.id)"
                  > {{ $t('删除') }} </a-button>
                </div>
              </td>
            </tr>
          </tbody>
        </table>
      </div>
    </div>

    <!-- 查看权限弹窗 -->
    <a-modal
      v-model:open="showPermModal"
      :title="viewingRole?.name + $t(' — 权限配置')"
      width="600px"
      :footer="null"
    >
      <div
        v-if="viewingRole"
        class="perm-modal-body"
      >
        <div class="perm-modal-info">
          <span class="info-item">
            <span class="info-label">{{ $t('层级') }}</span>
            <span class="info-value">{{ getRoleLevelLabel(viewingRole.level) }}</span>
          </span>
          <span class="info-item">
            <span class="info-label">{{ $t('类型') }}</span>
            <span class="info-value">{{ (viewingRole.is_builtin || viewingRole.is_system) ? $t('内置') : $t('自定义') }}</span>
          </span>
          <span class="info-item">
            <span class="info-label">{{ $t('使用人数') }}</span>
            <span class="info-value">{{ $t('\u007b0\u007d 人', [viewingRole.user_count || 0]) }}</span>
          </span>
        </div>
        <p
          v-if="viewingRole.description"
          class="perm-modal-desc"
        >
          {{ viewingRole.description }}
        </p>

        <div
          v-if="viewingRole.permissions?.length"
          class="perm-groups"
        >
          <div
            v-for="(perms, module) in getGroupedPermissions(viewingRole)"
            :key="module"
            class="perm-group"
          >
            <div class="perm-group-title">
              {{ module }}
              <span class="perm-group-count">{{ perms.length }}</span>
            </div>
            <div class="perm-list">
              <span
                v-for="perm in perms"
                :key="perm.id"
                class="perm-tag"
              >{{ perm.name }}</span>
            </div>
          </div>
        </div>
        <div
          v-else
          class="perm-empty"
        > {{ $t('暂无权限配置') }} </div>
      </div>
    </a-modal>
  </div>
</template>

<style scoped>
.roles-view {
  display: flex;
  flex-direction: column;
  gap: 16px;
  padding-top: 20px;
}

.stats-bar {
  display: flex;
  align-items: center;
  gap: 24px;
  padding: 12px 20px;
  background: #f9fafb;
  border: 1px solid #e5e7eb;
  border-radius: 6px;
  margin: 0 20px;
}

.stat-item {
  display: flex;
  align-items: center;
  gap: 8px;
}

.stat-label {
  font-size: 13px;
  color: #6b7280;
}

.stat-value {
  font-size: 15px;
  font-weight: 600;
  color: #1f2937;
}

.roles-loading {
  display: flex;
  align-items: center;
  justify-content: center;
  gap: 8px;
  padding: 40px;
  color: #6b7280;
}

.role-sections {
  display: flex;
  flex-direction: column;
  gap: 24px;
  padding: 0 20px;
  overflow-y: auto;
}

.role-section {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.section-header {
  display: flex;
  align-items: center;
  gap: 8px;
}

.section-title {
  font-size: 13px;
  font-weight: 600;
  color: #374151;
}

.section-count {
  font-size: 12px;
  color: #9ca3af;
  background: #f3f4f6;
  padding: 1px 8px;
  border-radius: 10px;
}

.role-table {
  width: 100%;
  border-collapse: collapse;
  font-size: 13px;
}

.role-table th {
  text-align: left;
  padding: 8px 12px;
  font-weight: 500;
  color: #6b7280;
  border-bottom: 1px solid #e5e7eb;
  background: #f9fafb;
}

.role-table td {
  padding: 10px 12px;
  border-bottom: 1px solid #f3f4f6;
  color: #374151;
}

.role-table tr:hover td {
  background: #f9fafb;
}

.role-name {
  font-weight: 500;
  color: #1f2937;
}

.role-desc {
  color: #6b7280;
  font-size: 12px;
}

.role-count {
  color: #6b7280;
}

.type-chip {
  display: inline-block;
  padding: 2px 8px;
  border-radius: 4px;
  font-size: 11px;
  font-weight: 500;
}

.type-chip.builtin {
  background: #eff6ff;
  color: #2563eb;
}

.type-chip.custom {
  background: #f0fdf4;
  color: #16a34a;
}

.row-actions {
  display: flex;
  gap: 4px;
}

/* 权限弹窗样式 */
.perm-modal-body {
  display: flex;
  flex-direction: column;
  gap: 16px;
}

.perm-modal-info {
  display: flex;
  gap: 24px;
  padding: 12px 16px;
  background: #f9fafb;
  border-radius: 6px;
}

.info-item {
  display: flex;
  align-items: center;
  gap: 6px;
}

.info-label {
  font-size: 12px;
  color: #6b7280;
}

.info-value {
  font-size: 13px;
  font-weight: 500;
  color: #1f2937;
}

.perm-modal-desc {
  margin: 0;
  font-size: 13px;
  color: #6b7280;
  line-height: 1.5;
}

.perm-groups {
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.perm-group {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.perm-group-title {
  font-size: 12px;
  font-weight: 600;
  color: #374151;
  display: flex;
  align-items: center;
  gap: 6px;
}

.perm-group-count {
  font-size: 11px;
  color: #9ca3af;
  font-weight: 400;
}

.perm-list {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}

.perm-tag {
  display: inline-block;
  padding: 3px 10px;
  background: #f3f4f6;
  border-radius: 4px;
  font-size: 12px;
  color: #374151;
}

.perm-empty {
  text-align: center;
  padding: 24px;
  color: #9ca3af;
  font-size: 13px;
}
</style>

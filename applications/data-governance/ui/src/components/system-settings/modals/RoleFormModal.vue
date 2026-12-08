<script setup>
import { computed, ref, watch } from 'vue'
import { t } from '@/i18n'

const props = defineProps({
  open: { type: Boolean, default: false },
  isEditRole: { type: Boolean, default: false },
  roleForm: { type: Object, required: true },
  permissionList: { type: Array, default: () => [] },
  groupPermissions: { type: Object, default: () => ({}) },
})

const emit = defineEmits(['update:open', 'submit'])

const openProxy = computed({
  get: () => props.open,
  set: (value) => emit('update:open', value),
})

// 搜索过滤
const searchText = ref('')

// 构建树形数据
const treeData = computed(() => {
  const groups = props.groupPermissions
  if (!groups || !Object.keys(groups).length) return []

  return Object.entries(groups).map(([module, perms]) => ({
    key: `module_${module}`,
    title: module,
    children: (perms || []).map(p => ({
      key: p.id,
      title: p.name,
      code: p.code,
    }))
  }))
})

// 过滤后的树形数据
const filteredTreeData = computed(() => {
  if (!searchText.value) return treeData.value
  const keyword = searchText.value.toLowerCase()
  return treeData.value
    .map(group => {
      const filteredChildren = group.children.filter(
        p => p.title.toLowerCase().includes(keyword) || p.code.toLowerCase().includes(keyword)
      )
      if (filteredChildren.length === 0) return null
      return { ...group, children: filteredChildren }
    })
    .filter(Boolean)
})

// 所有叶子节点的key（权限ID）
const allPermissionKeys = computed(() => {
  return treeData.value.flatMap(g => g.children.map(c => c.key))
})

// 选中的权限ID（双向同步）
const checkedKeys = computed({
  get: () => props.roleForm.permission_ids || [],
  set: (val) => {
    // 过滤掉模块级别的key，只保留权限ID
    props.roleForm.permission_ids = val.filter(k => typeof k === 'number')
  }
})

// 展开的节点
const expandedKeys = ref([])

// 打开弹窗时展开所有模块
watch(() => props.open, (val) => {
  if (val) {
    expandedKeys.value = treeData.value.map(g => g.key)
    searchText.value = ''
  }
})

// 全选/反选
function selectAll() {
  props.roleForm.permission_ids = [...allPermissionKeys.value]
}

function deselectAll() {
  props.roleForm.permission_ids = []
}

// 模块级全选/反选
function toggleModule(moduleKey) {
  const group = treeData.value.find(g => g.key === moduleKey)
  if (!group) return
  const modulePermIds = group.children.map(c => c.key)
  const currentIds = new Set(props.roleForm.permission_ids || [])
  const allSelected = modulePermIds.every(id => currentIds.has(id))

  if (allSelected) {
    // 反选该模块
    props.roleForm.permission_ids = [...currentIds].filter(id => !modulePermIds.includes(id))
  } else {
    // 全选该模块
    modulePermIds.forEach(id => currentIds.add(id))
    props.roleForm.permission_ids = [...currentIds]
  }
}

// 计算模块选中状态
function getModuleCheckState(moduleKey) {
  const group = treeData.value.find(g => g.key === moduleKey)
  if (!group) return { checked: false, indeterminate: false }
  const modulePermIds = group.children.map(c => c.key)
  const currentIds = new Set(props.roleForm.permission_ids || [])
  const selectedCount = modulePermIds.filter(id => currentIds.has(id)).length
  return {
    checked: selectedCount === modulePermIds.length,
    indeterminate: selectedCount > 0 && selectedCount < modulePermIds.length,
  }
}

// 切换单个权限
function togglePermission(permId) {
  const currentIds = new Set(props.roleForm.permission_ids || [])
  if (currentIds.has(permId)) {
    currentIds.delete(permId)
  } else {
    currentIds.add(permId)
  }
  props.roleForm.permission_ids = [...currentIds]
}

// 统计信息
const selectedCount = computed(() => (props.roleForm.permission_ids || []).length)
const totalCount = computed(() => allPermissionKeys.value.length)

function handleSubmit() {
  emit('submit')
}
</script>

<template>
  <a-modal
    v-model:open="openProxy"
    :title="isEditRole ? $t('编辑自定义角色') : $t('添加自定义角色')"
    width="720px"
    :ok-text="$t('保存角色')"
    :cancel-text="$t('取消')"
    @ok="handleSubmit"
  >
    <div class="form-body">
      <!-- 基础信息 -->
      <div class="form-section">
        <h4 class="section-title"> {{ $t('基础信息') }} </h4>
        <div class="form-row">
          <div class="form-group">
            <label class="form-label">{{ $t('角色名称') }} <span class="required">*</span></label>
            <a-input
              v-model:value="roleForm.name"
              :placeholder="$t('例如：高级数据分析师')"
            />
          </div>
          <div class="form-group">
            <label class="form-label">{{ $t('角色编码') }}</label>
            <a-input
              v-model:value="roleForm.code"
              :placeholder="$t('英文编码，如 senior_analyst')"
              :disabled="isEditRole"
            />
          </div>
        </div>
        <div class="form-row">
          <div
            v-if="!isEditRole"
            class="form-group"
          >
            <label class="form-label">{{ $t('角色层级') }}</label>
            <a-select
              v-model:value="roleForm.level"
              style="width: 100%"
            >
              <a-select-option value="system"> {{ $t('系统级') }} </a-select-option>
              <a-select-option value="project"> {{ $t('项目级') }} </a-select-option>
            </a-select>
          </div>
          <div
            class="form-group"
            :class="{ 'full-width': isEditRole }"
          >
            <label class="form-label">{{ $t('角色描述') }}</label>
            <a-textarea
              v-model:value="roleForm.description"
              :placeholder="$t('简短描述该角色的职责...')"
              :rows="2"
            />
          </div>
        </div>
      </div>

      <!-- 功能权限 - 树形选择 -->
      <div class="form-section">
        <div class="perm-header">
          <h4
            class="section-title"
            style="border: none; padding: 0; margin: 0;"
          > {{ $t('功能权限') }} </h4>
          <span class="perm-stats">{{ $t('已选 \u007b0\u007d / \u007b1\u007d', [selectedCount, totalCount]) }}</span>
        </div>

        <!-- 工具栏 -->
        <div class="perm-toolbar">
          <a-input-search
            v-model:value="searchText"
            :placeholder="$t('搜索权限...')"
            size="small"
            style="width: 200px"
            allow-clear
          />
          <div class="perm-actions">
            <a-button
              size="small"
              type="link"
              @click="selectAll"
            > {{ $t('全选') }} </a-button>
            <a-button
              size="small"
              type="link"
              @click="deselectAll"
            > {{ $t('清空') }} </a-button>
          </div>
        </div>

        <!-- 权限树 -->
        <div
          v-if="filteredTreeData.length"
          class="perm-tree-container"
        >
          <div
            v-for="group in filteredTreeData"
            :key="group.key"
            class="perm-module"
          >
            <!-- 模块头部（带全选） -->
            <div
              class="perm-module-header"
              @click="toggleModule(group.key)"
            >
              <a-checkbox
                :checked="getModuleCheckState(group.key).checked"
                :indeterminate="getModuleCheckState(group.key).indeterminate"
                @click.stop
                @change="toggleModule(group.key)"
              />
              <span class="module-name">{{ group.title }}</span>
              <span class="module-count">{{ $t('\u007b0\u007d项', [group.children.length]) }}</span>
            </div>
            <!-- 权限列表 -->
            <div class="perm-module-body">
              <div
                v-for="perm in group.children"
                :key="perm.key"
                class="perm-item"
                @click="togglePermission(perm.key)"
              >
                <a-checkbox
                  :checked="(roleForm.permission_ids || []).includes(perm.key)"
                  @click.stop
                  @change="togglePermission(perm.key)"
                />
                <span class="perm-name">{{ perm.title }}</span>
                <span class="perm-code">{{ perm.code }}</span>
              </div>
            </div>
          </div>
        </div>
        <div
          v-else
          class="perm-empty"
        >
          {{ searchText ? $t('未找到匹配的权限') : $t('暂无可用权限点') }}
        </div>
      </div>
    </div>
  </a-modal>
</template>

<style scoped>
.form-body {
  display: flex;
  flex-direction: column;
  gap: 24px;
  padding-top: 8px;
}

.form-section {
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.section-title {
  margin: 0;
  font-size: 14px;
  font-weight: 600;
  color: #1f2937;
  padding-bottom: 8px;
  border-bottom: 1px solid #e5e7eb;
}

.form-row {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 16px;
}

.form-group {
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.form-group.full-width {
  grid-column: 1 / -1;
}

.form-label {
  font-size: 13px;
  font-weight: 600;
  color: #374151;
}

.required {
  color: #dc2626;
}

/* 权限区域 */
.perm-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding-bottom: 8px;
  border-bottom: 1px solid #e5e7eb;
}

.perm-stats {
  font-size: 12px;
  color: #6b7280;
}

.perm-toolbar {
  display: flex;
  align-items: center;
  justify-content: space-between;
}

.perm-actions {
  display: flex;
  gap: 4px;
}

/* 权限树容器 */
.perm-tree-container {
  max-height: 360px;
  overflow-y: auto;
  border: 1px solid #e5e7eb;
  border-radius: 8px;
}

.perm-module {
  border-bottom: 1px solid #f3f4f6;
}

.perm-module:last-child {
  border-bottom: none;
}

.perm-module-header {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 10px 14px;
  background: #f9fafb;
  cursor: pointer;
  user-select: none;
  transition: background 0.15s;
}

.perm-module-header:hover {
  background: #f3f4f6;
}

.module-name {
  font-size: 13px;
  font-weight: 600;
  color: #1f2937;
  flex: 1;
}

.module-count {
  font-size: 11px;
  color: #9ca3af;
}

.perm-module-body {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 0;
}

.perm-item {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 8px 14px 8px 32px;
  cursor: pointer;
  transition: background 0.1s;
}

.perm-item:hover {
  background: #f0f9ff;
}

.perm-name {
  font-size: 13px;
  color: #374151;
  flex: 1;
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.perm-code {
  font-size: 11px;
  color: #9ca3af;
  font-family: monospace;
  flex-shrink: 0;
}

.perm-empty {
  padding: 32px;
  color: #9ca3af;
  text-align: center;
  background: #f9fafb;
  border: 1px solid #e5e7eb;
  border-radius: 8px;
}
</style>

<script setup>
import { computed } from 'vue'
import { t } from '@/i18n'

const props = defineProps({
  open: { type: Boolean, default: false },
  isEditMember: { type: Boolean, default: false },
  memberForm: { type: Object, required: true },
  globalRoles: { type: Array, default: () => [] },
  deptList: { type: Array, default: () => [] },
})

const emit = defineEmits(['update:open', 'submit'])

const openProxy = computed({
  get: () => props.open,
  set: (value) => emit('update:open', value),
})

// 只显示系统级角色。项目角色在项目成员里分配。
const systemRoles = computed(() => {
  return props.globalRoles.filter(r => r.level === 'system' && r.is_active !== false)
})

// 将部门树扁平化为选项列表
const deptOptions = computed(() => {
  const options = []
  function flatten(nodes, prefix = '') {
    for (const node of nodes) {
      const label = prefix ? `${prefix} / ${node.name}` : node.name
      options.push({ value: node.id, label })
      if (node.children?.length) {
        flatten(node.children, label)
      }
    }
  }
  flatten(props.deptList)
  return options
})

function handleSubmit() {
  emit('submit')
}
</script>

<template>
  <a-modal
    v-model:open="openProxy"
    :title="isEditMember ? $t('编辑用户') : $t('添加新用户')"
    width="600px"
    :ok-text="isEditMember ? $t('确认修改') : $t('确认添加')"
    :cancel-text="$t('取消')"
    @ok="handleSubmit"
  >
    <div class="form-body">
      <!-- 基础信息 -->
      <div class="form-section">
        <h4 class="section-title"> {{ $t('基础信息') }} </h4>
        <div class="form-row">
          <div class="form-group">
            <label class="form-label">{{ $t('用户名') }} <span class="required">*</span></label>
            <a-input
              v-model:value="memberForm.username"
              :placeholder="$t('字母、数字、下划线、横线或点，至少 3 位')"
              :disabled="isEditMember"
            />
            <span
              v-if="!isEditMember"
              class="form-hint"
            > {{ $t('用户名全平台唯一，保存时会自动检查是否已存在。') }} </span>
          </div>
          <div class="form-group">
            <label class="form-label">{{ $t('姓名') }}</label>
            <a-input
              v-model:value="memberForm.full_name"
              :placeholder="$t('输入用户姓名')"
            />
          </div>
        </div>
        <div class="form-row">
          <div class="form-group">
            <label class="form-label">{{ $t('邮箱') }}</label>
            <a-input
              v-model:value="memberForm.email"
              :placeholder="$t('邮箱地址（选填，不可与已有用户重复）')"
              :disabled="isEditMember"
            />
          </div>
          <div
            v-if="!isEditMember"
            class="form-group"
          >
            <label class="form-label">{{ $t('密码') }} <span class="required">*</span></label>
            <a-input-password
              v-model:value="memberForm.password"
              :placeholder="$t('输入初始密码（至少 6 位）')"
            />
          </div>
          <div
            v-else
            class="form-group"
          >
            <label class="form-label">{{ $t('状态') }}</label>
            <a-select
              v-model:value="memberForm.status"
              style="width: 100%"
            >
              <a-select-option value="pending_initial_password"> {{ $t('首次改密') }} </a-select-option>
              <a-select-option value="active"> {{ $t('活跃') }} </a-select-option>
              <a-select-option value="disabled"> {{ $t('停用') }} </a-select-option>
            </a-select>
          </div>
        </div>
        <div class="form-row">
          <div class="form-group full-width">
            <label class="form-label">{{ $t('所属部门') }}</label>
            <a-select
              v-model:value="memberForm.department_id"
              style="width: 100%"
              :placeholder="$t('选择所属部门（选填）')"
              allow-clear
              show-search
              :filter-option="(input, option) => option.label.toLowerCase().includes(input.toLowerCase())"
              :options="deptOptions"
            />
          </div>
        </div>
      </div>

      <!-- 角色分配 -->
      <div class="form-section">
        <h4 class="section-title"> {{ $t('角色分配') }} </h4>
        <div class="form-group">
          <label class="form-label">{{ $t('系统角色') }}</label>
          <a-select
            v-model:value="memberForm.role_ids"
            mode="multiple"
            style="width: 100%"
            :placeholder="$t('选择系统角色（可多选）')"
            :options="systemRoles.map(r => ({ value: r.id, label: r.name }))"
          />
          <span class="form-hint"> {{ $t('普通用户可登录平台、创建项目或加入项目；项目内权限在项目成员中分配。') }} </span>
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
  gap: 16px;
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
  gap: 8px;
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

.form-hint {
  font-size: 12px;
  color: #9ca3af;
  line-height: 1.5;
}
</style>

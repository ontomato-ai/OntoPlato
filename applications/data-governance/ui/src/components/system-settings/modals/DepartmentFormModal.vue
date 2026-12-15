<script setup>
import { computed } from 'vue'
import { t } from '@/i18n'

const props = defineProps({
  open: { type: Boolean, default: false },
  isEditDept: { type: Boolean, default: false },
  deptForm: { type: Object, required: true },
  deptList: { type: Array, default: () => [] },
})

const emit = defineEmits(['update:open', 'submit'])

const openProxy = computed({
  get: () => props.open,
  set: (value) => emit('update:open', value),
})

function handleSubmit() {
  emit('submit')
}
</script>

<template>
  <a-modal
    v-model:open="openProxy"
    :title="isEditDept ? $t('编辑组织') : $t('新增组织')"
    width="400px"
    :ok-text="isEditDept ? $t('确认修改') : $t('确认添加')"
    :cancel-text="$t('取消')"
    @ok="handleSubmit"
  >
    <div class="form-body">
      <div class="form-group">
        <label class="form-label">{{ $t('组织名称') }} <span class="required">*</span></label>
        <a-input
          v-model:value="deptForm.name"
          :placeholder="$t('输入组织名称')"
        />
      </div>
      <div class="form-group">
        <label class="form-label">{{ $t('组织编码') }}</label>
        <a-input
          v-model:value="deptForm.code"
          :placeholder="$t('不填则系统自动生成')"
        />
      </div>
      <div class="form-group">
        <label class="form-label">{{ $t('上级组织') }}</label>
        <a-select
          v-model:value="deptForm.parent_id"
          :placeholder="$t('选择上级组织（留空为顶级）')"
          style="width: 100%"
          allow-clear
        >
          <a-select-option
            v-for="dept in deptList"
            :key="dept.id"
            :value="dept.id"
          >
            {{ dept.name }}
          </a-select-option>
        </a-select>
      </div>
      <div class="form-group">
        <label class="form-label">{{ $t('组织描述') }}</label>
        <a-textarea
          v-model:value="deptForm.description"
          :placeholder="$t('简短描述部门职责...')"
          :rows="2"
        />
      </div>
    </div>
  </a-modal>
</template>

<style scoped>
.form-body {
  display: flex;
  flex-direction: column;
  gap: 16px;
}

.form-group {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.form-label {
  font-size: 13px;
  font-weight: 600;
  color: #1e293b;
}

.required {
  color: #dc2626;
}
</style>

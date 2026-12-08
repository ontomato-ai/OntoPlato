<script setup>
import { computed } from 'vue'
import { t } from '@/i18n'

const props = defineProps({
  open: { type: Boolean, default: false },
  isEditing: { type: Boolean, default: false },
  formData: { type: Object, required: true },
  loading: { type: Boolean, default: false },
  domains: { type: Array, default: () => [] }
})

const emit = defineEmits(['cancel', 'ok'])

const canSave = computed(() => {
  return props.formData.name?.trim()
})

function handleCancel() {
  emit('cancel')
}

function handleOk() {
  if (!canSave.value) return
  emit('ok')
}
</script>

<template>
  <a-modal
    :open="open"
    :title="isEditing ? $t('编辑域') : $t('创建域')"
    width="480px"
    :mask-closable="false"
    :ok-text="isEditing ? $t('保存') : $t('创建')"
    :cancel-text="$t('取消')"
    :confirm-loading="loading"
    :ok-button-props="{ disabled: !canSave }"
    @cancel="handleCancel"
    @ok="handleOk"
  >
    <a-form layout="vertical">
      <a-form-item
        :label="$t('域名称')"
        required
        :rules="[{ required: true, message: $t('请输入域名称') }]"
      >
        <a-input
          v-model:value="formData.name"
          :placeholder="$t('如: 客户域')"
        />
      </a-form-item>

      <a-form-item :label="$t('上级域')">
        <a-select
          v-model:value="formData.parent_domain_id"
          :placeholder="$t('可选，不选择则创建为顶级域')"
          allow-clear
          show-search
          option-filter-prop="label"
        >
          <a-select-option
            v-for="d in domains"
            :key="d.id"
            :value="d.id"
            :label="d.name"
          >
            {{ d.name }}
          </a-select-option>
        </a-select>
      </a-form-item>

      <a-form-item :label="$t('颜色')">
        <div class="color-picker-wrap">
          <input
            v-model="formData.color"
            type="color"
            class="color-input"
          >
          <a-input
            v-model:value="formData.color"
            placeholder="#6366f1"
            style="flex: 1; margin-left: 8px"
          />
        </div>
      </a-form-item>

      <a-form-item :label="$t('描述')">
        <a-textarea
          v-model:value="formData.description"
          :placeholder="$t('请输入域描述...')"
          :rows="2"
        />
      </a-form-item>
    </a-form>
  </a-modal>
</template>

<style scoped>
.color-picker-wrap {
  display: flex;
  align-items: center;
}

.color-input {
  width: 48px;
  height: 32px;
  border: 1px solid #d9d9d9;
  border-radius: 6px;
  cursor: pointer;
}

.color-input:hover {
  border-color: #4096ff;
}
</style>

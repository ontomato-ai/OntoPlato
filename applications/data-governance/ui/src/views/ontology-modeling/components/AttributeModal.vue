<script setup>
import { computed } from 'vue'
import { t } from '@/i18n'

const props = defineProps({
  open: { type: Boolean, default: false },
  isEditing: { type: Boolean, default: false },
  formData: { type: Object, required: true },
  loading: { type: Boolean, default: false }
})

const emit = defineEmits(['cancel', 'ok'])

const canSave = computed(() => {
  return props.formData.name?.trim() && props.formData.alias?.trim()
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
    :title="isEditing ? $t('编辑属性') : $t('添加属性')"
    width="520px"
    :mask-closable="false"
    :ok-text="$t('保存')"
    :cancel-text="$t('取消')"
    :confirm-loading="loading"
    :ok-button-props="{ disabled: !canSave }"
    @cancel="handleCancel"
    @ok="handleOk"
  >
    <a-form layout="vertical">
      <a-form-item
        :label="$t('英文名称')"
        required
        :rules="[{ required: true, message: $t('请输入属性英文名称') }]"
      >
        <a-input
          v-model:value="formData.name"
          :placeholder="$t('如: customerName')"
          :disabled="isEditing"
        />
      </a-form-item>

      <a-form-item
        :label="$t('中文语义名称')"
        required
        :rules="[{ required: true, message: $t('请输入属性中文语义名称') }]"
      >
        <a-input
          v-model:value="formData.alias"
          :placeholder="$t('如: 客户名称')"
        />
      </a-form-item>

      <a-form-item :label="$t('数据类型')">
        <a-select
          v-model:value="formData.type"
          :placeholder="$t('请选择类型')"
          style="width: 100%"
        >
          <a-select-option value="varchar">
            varchar
          </a-select-option>
          <a-select-option value="text">
            text
          </a-select-option>
          <a-select-option value="int">
            int
          </a-select-option>
          <a-select-option value="bigint">
            bigint
          </a-select-option>
          <a-select-option value="double">
            double
          </a-select-option>
          <a-select-option value="decimal">
            decimal
          </a-select-option>
          <a-select-option value="timestamp">
            timestamp
          </a-select-option>
          <a-select-option value="date">
            date
          </a-select-option>
          <a-select-option value="boolean">
            boolean
          </a-select-option>
        </a-select>
      </a-form-item>

      <a-form-item>
        <a-checkbox
          v-model:checked="formData.is_pk"
          disabled
        > {{ $t('主键（主键固定为 id 字段）') }} </a-checkbox>
      </a-form-item>

      <a-form-item :label="$t('描述')">
        <a-textarea
          v-model:value="formData.description"
          :placeholder="$t('请输入属性描述...')"
          :rows="2"
        />
      </a-form-item>
    </a-form>
  </a-modal>
</template>

<style scoped>
/* 属性模态框样式 */
</style>

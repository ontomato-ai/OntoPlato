<template>
  <a-modal
    :open="open"
    :title="isLockMode ? $t('锁定本体内容') : $t('本体锁定管理')"
    :width="isLockMode ? 520 : 720"
    :confirm-loading="loading"
    :ok-text="isLockMode ? $t('确认锁定') : $t('解锁选中')"
    :ok-button-props="{ disabled: isLockMode ? !targets.length : !checkedTargets.length || !canEdit }"
    :cancel-text="isLockMode ? $t('取消') : $t('关闭')"
    @ok="handleOk"
    @cancel="close"
  >
    <!-- 加锁：把"锁了什么、锁了会怎样"说清楚，原因可留空 -->
    <template v-if="isLockMode">
      <p class="ontology-lock-hint"> {{ $t('锁定后 AI 不可再修改这些内容（对象/属性/关系都改不动），只能新增指向它的关系； 解锁只能由人在这里操作，AI 无权解锁。') }} </p>
      <ul class="ontology-lock-targets">
        <li v-for="target in targets" :key="`${target.target_type}:${target.target_key}`">
          <span class="ontology-lock-targets__type">{{ lockTypeLabel(target.target_type) }}</span>
          <span class="ontology-lock-targets__name">{{ target.label || target.target_key }}</span>
        </li>
      </ul>
      <a-form layout="vertical" class="ontology-lock-form">
        <a-form-item :label="$t('锁定原因（可选）')">
          <a-input
            v-model:value="reason"
            :placeholder="$t('例如：本期已评审定稿，不允许再改')"
            :maxlength="200"
          />
        </a-form-item>
        <a-form-item>
          <a-checkbox v-model:checked="cascade"> {{ $t('同时锁定下级内容（业务域 → 对象 → 属性）') }} </a-checkbox>
        </a-form-item>
        <a-form-item v-if="hasEntityTarget">
          <a-checkbox v-model:checked="allowExtend"> {{ $t('允许在锁定对象下新增属性') }} </a-checkbox>
          <div class="ontology-lock-form__tip">{{ $t('默认不允许；确需继续扩属性时再勾。') }}</div>
        </a-form-item>
      </a-form>
    </template>

    <!-- 锁定清单：勾选批量解锁。随上级锁定的项不在清单里（清单只列显式锁）。 -->
    <template v-else>
      <p class="ontology-lock-hint"> {{ $t('这里只列显式锁定的项；随业务域/对象一起被锁的下级内容不重复列出（解锁上级即一并放开）。') }} </p>
      <div v-if="!locks.length" class="ontology-lock-empty"> {{ $t('当前本体没有锁定项。') }} </div>
      <div v-else class="ontology-lock-list">
        <div class="ontology-lock-list__head">
          <a-checkbox
            :checked="allChecked"
            :indeterminate="someChecked"
            @change="toggleAll"
          > {{ $t('全选（\u007b0\u007d 项）', [locks.length]) }} </a-checkbox>
        </div>
        <label
          v-for="row in locks"
          :key="`${row.target_type}:${row.target_key}`"
          class="ontology-lock-row"
          :class="{ 'is-checked': checkedKeys.includes(lockRowKey(row)) }"
        >
          <a-checkbox
            :checked="checkedKeys.includes(lockRowKey(row))"
            @change="() => toggleRow(row)"
          />
          <span class="ontology-lock-row__body">
            <span class="ontology-lock-row__main">
              <span class="ontology-lock-row__type">{{ row.type_label }}</span>
              <span class="ontology-lock-row__name">{{ row.label }}</span>
              <span v-if="row.path_text" class="ontology-lock-row__path">{{ row.path_text }}</span>
            </span>
            <span class="ontology-lock-row__meta">
              <span v-if="row.reason">{{ $t('原因：\u007b0\u007d', [row.reason]) }}</span>
              <span v-if="row.allow_extend">{{ $t('允许新增属性') }}</span>
              <span v-if="row.locked_at">{{ formatTime(row.locked_at) }}</span>
            </span>
          </span>
        </label>
      </div>
    </template>
  </a-modal>
</template>

<script setup>
import { computed, ref, watch } from 'vue'
import { ontologyLockTypeLabel } from './workbenchOntologyLocks.js'
import { t } from '@/i18n'

const props = defineProps({
  open: { type: Boolean, default: false },
  mode: { type: String, default: 'lock' },
  targets: { type: Array, default: () => [] },
  locks: { type: Array, default: () => [] },
  loading: { type: Boolean, default: false },
  canEdit: { type: Boolean, default: true },
})

const emit = defineEmits(['update:open', 'submit-lock', 'submit-unlock'])

const isLockMode = computed(() => props.mode !== 'list')
const reason = ref('')
const cascade = ref(true)
const allowExtend = ref(false)
const checkedKeys = ref([])

const hasEntityTarget = computed(() => (props.targets || []).some(item => item?.target_type === 'entity'))
const lockTypeLabel = ontologyLockTypeLabel

function lockRowKey(row = {}) {
  return `${row.target_type}:${row.target_key}`
}

const allChecked = computed(() => props.locks.length > 0 && checkedKeys.value.length === props.locks.length)
const someChecked = computed(() => checkedKeys.value.length > 0 && !allChecked.value)
const checkedTargets = computed(() => (props.locks || [])
  .filter(row => checkedKeys.value.includes(lockRowKey(row)))
  .map(row => ({ target_type: row.target_type, target_key: row.target_key })))

watch(() => props.open, (open) => {
  if (!open) return
  reason.value = ''
  cascade.value = true
  allowExtend.value = false
  checkedKeys.value = []
})

function toggleAll(event) {
  checkedKeys.value = event?.target?.checked ? props.locks.map(lockRowKey) : []
}

function toggleRow(row) {
  const key = lockRowKey(row)
  checkedKeys.value = checkedKeys.value.includes(key)
    ? checkedKeys.value.filter(item => item !== key)
    : [...checkedKeys.value, key]
}

function close() {
  emit('update:open', false)
}

function handleOk() {
  if (isLockMode.value) {
    emit('submit-lock', {
      targets: props.targets,
      reason: reason.value,
      cascade: cascade.value,
      allow_extend: allowExtend.value,
    })
    return
  }
  if (!checkedTargets.value.length) return
  emit('submit-unlock', checkedTargets.value)
}

function formatTime(value) {
  const date = new Date(value)
  if (Number.isNaN(date.getTime())) return ''
  const pad = number => String(number).padStart(2, '0')
  return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())} ${pad(date.getHours())}:${pad(date.getMinutes())}`
}
</script>

<style scoped>
.ontology-lock-hint {
  margin: 0 0 12px;
  color: #475569;
  font-size: 13px;
  line-height: 1.6;
}

.ontology-lock-targets {
  margin: 0 0 14px;
  padding: 10px 12px;
  border-radius: 10px;
  background: #f8fafc;
  list-style: none;
}

.ontology-lock-targets li {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 3px 0;
  font-size: 13px;
  color: #0f172a;
}

.ontology-lock-targets__type,
.ontology-lock-row__type {
  flex: 0 0 auto;
  padding: 1px 7px;
  border-radius: 999px;
  background: #eef2ff;
  color: #4338ca;
  font-size: 11px;
  line-height: 16px;
}

.ontology-lock-form__tip {
  margin-top: 4px;
  color: #94a3b8;
  font-size: 12px;
}

.ontology-lock-empty {
  padding: 22px 0;
  color: #94a3b8;
  font-size: 13px;
  text-align: center;
}

.ontology-lock-list {
  max-height: 380px;
  overflow-y: auto;
}

.ontology-lock-list__head {
  padding: 0 0 8px;
  border-bottom: 1px solid #eef2f7;
  margin-bottom: 6px;
}

.ontology-lock-row {
  display: flex;
  align-items: flex-start;
  gap: 10px;
  padding: 8px 10px;
  border: 1px solid #e9eef5;
  border-radius: 10px;
  margin-bottom: 6px;
  cursor: pointer;
}

.ontology-lock-row.is-checked {
  border-color: #c7d2fe;
  background: #f5f7ff;
}

.ontology-lock-row__body {
  min-width: 0;
  display: flex;
  flex-direction: column;
  gap: 2px;
}

.ontology-lock-row__main {
  display: flex;
  align-items: center;
  gap: 8px;
  min-width: 0;
}

.ontology-lock-row__name {
  font-size: 13px;
  color: #0f172a;
  font-weight: 500;
}

.ontology-lock-row__path,
.ontology-lock-row__meta {
  color: #94a3b8;
  font-size: 12px;
}

.ontology-lock-row__meta {
  display: flex;
  flex-wrap: wrap;
  gap: 10px;
}
</style>

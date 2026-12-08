<template>
  <div class="friendly-schedule-editor">
    <div class="friendly-schedule-mode-row">
      <a-segmented
        :value="model.kind"
        :options="kindOptions"
        :disabled="advancedCron"
        @change="handleKindChange"
      />
      <a-checkbox v-model:checked="advancedCron" @change="handleAdvancedToggle"> {{ $t('高级 Cron') }} </a-checkbox>
    </div>

    <a-form-item v-if="model.kind === 'cron'" :label="$t('Cron 表达式')" required>
      <a-input
        :value="model.cron"
        :placeholder="$t('例如 0 2 * * *')"
        @update:value="value => update({ cron: String(value || '').trim() })"
      />
    </a-form-item>

    <template v-else>
      <div class="friendly-schedule-grid">
        <a-form-item v-if="model.kind === 'interval'" :label="$t('执行频率')" required>
          <div class="interval-row">
            <a-input-number
              :value="intervalAmount"
              :min="1"
              :max="intervalUnit === 'hour' ? 24 : 59"
              style="width: 110px"
              @update:value="handleIntervalAmount"
            />
            <a-segmented
              :value="intervalUnit"
              :options="[{ label: $t('分钟'), value: 'minute' }, { label: $t('小时'), value: 'hour' }]"
              @change="handleIntervalUnit"
            />
          </div>
        </a-form-item>
        <a-form-item
          v-if="model.kind !== 'interval'"
          :label="$t('执行时间')"
          required
        >
          <a-time-picker
            :value="timeValue"
            value-format="HH:mm"
            format="HH:mm"
            class="full-width"
            @update:value="value => update({ time: value || '02:00' })"
          />
        </a-form-item>
        <a-form-item v-if="showTimezone" :label="$t('时区')" required>
          <a-select
            :value="model.timezone"
            :options="SCHEDULE_TIMEZONE_OPTIONS"
            @update:value="value => update({ timezone: value || 'Asia/Shanghai' })"
          />
        </a-form-item>
        <a-form-item v-if="model.kind === 'weekly'" :label="$t('星期')" required>
          <a-checkbox-group
            :value="model.weekdays"
            :options="weekdayOptions"
            @change="value => update({ weekdays: [...value].sort((a, b) => a - b) })"
          />
        </a-form-item>
        <a-form-item v-if="model.kind === 'monthly'" :label="$t('每月日期')" required>
          <a-input-number
            :value="model.monthDay"
            :min="1"
            :max="28"
            style="width: 110px"
            @update:value="value => update({ monthDay: Math.min(Math.max(Number(value) || 1, 1), 28) })"
          />
        </a-form-item>
      </div>
      <p class="friendly-schedule-summary">
        {{ $t('\u007b0\u007d，按时区 \u007b1\u007d 执行', [scheduleSummary(model), model.timezone || 'Asia/Shanghai']) }} </p>
    </template>
  </div>
</template>

<script setup>
import { computed, ref } from 'vue'
import {
  SCHEDULE_TIMEZONE_OPTIONS,
  WEEKDAY_LABELS,
  emptyScheduleModel,
  scheduleSummary,
} from './scheduleCron.js'
import { t } from '@/i18n'

const props = defineProps({
  modelValue: { type: Object, default: () => emptyScheduleModel() },
  /** 是否允许「每 N 分钟/小时」间隔模式。 */
  intervalAllowed: { type: Boolean, default: true },
  /** 是否显示时区选择（由父级承载时可关闭）。 */
  showTimezone: { type: Boolean, default: true },
})
const emit = defineEmits(['update:modelValue'])

const advancedCron = ref(String(props.modelValue?.kind) === 'cron')
const weekdayOptions = WEEKDAY_LABELS.map((label, value) => ({ label, value }))

const model = computed(() => {
  const value = props.modelValue && typeof props.modelValue === 'object' ? props.modelValue : {}
  return { ...emptyScheduleModel(), ...value }
})
const kindOptions = computed(() => {
  const options = []
  if (props.intervalAllowed) options.push({ label: t('按间隔'), value: 'interval' })
  options.push({ label: t('每天'), value: 'daily' })
  options.push({ label: t('每周'), value: 'weekly' })
  options.push({ label: t('每月'), value: 'monthly' })
  return options
})
const intervalUnit = computed(() => {
  const seconds = Number(model.value.intervalSeconds || 0)
  return seconds >= 3600 && seconds % 3600 === 0 ? 'hour' : 'minute'
})
const intervalAmount = computed(() => {
  const seconds = Math.max(Number(model.value.intervalSeconds || 3600), 60)
  return intervalUnit.value === 'hour' ? seconds / 3600 : seconds / 60
})
const timeValue = computed(() => model.value.time || '02:00')

function update(patch = {}) {
  emit('update:modelValue', { ...model.value, ...patch })
}

function handleKindChange(kind) {
  advancedCron.value = kind === 'cron'
  update({ kind })
}

function handleAdvancedToggle(event) {
  const checked = Boolean(event?.target?.checked)
  advancedCron.value = checked
  update({ kind: checked ? 'cron' : 'daily' })
}

function handleIntervalAmount(value) {
  const amount = Math.max(Number(value) || 1, 1)
  update({ intervalSeconds: intervalUnit.value === 'hour' ? amount * 3600 : amount * 60 })
}

function handleIntervalUnit(unit) {
  const seconds = Math.max(Number(model.value.intervalSeconds || 3600), 60)
  const minutes = Math.max(Math.round(seconds / 60), 1)
  update({ intervalSeconds: unit === 'hour' ? Math.max(Math.round(minutes / 60), 1) * 3600 : minutes * 60 })
}
</script>

<style scoped>
.friendly-schedule-editor { display: grid; gap: 8px; }
.friendly-schedule-mode-row { display: flex; align-items: center; justify-content: space-between; gap: 12px; flex-wrap: wrap; }
.friendly-schedule-mode-row :deep(.ant-segmented) { min-width: 0; }
.friendly-schedule-grid { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 0 14px; }
.friendly-schedule-grid :deep(.ant-form-item) { min-width: 0; margin-bottom: 8px; }
.interval-row { display: flex; align-items: center; gap: 8px; }
.full-width { width: 100%; }
.friendly-schedule-summary { margin: 0; color: #64748b; font-size: 12px; line-height: 1.6; }
@media (max-width: 560px) {
  .friendly-schedule-grid { grid-template-columns: 1fr; }
}
</style>

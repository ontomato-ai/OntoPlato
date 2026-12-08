<template>
  <div v-for="lane in lanes" :key="lane.label" class="sync-record-progress">
    <span>{{ lane.label }}</span>
    <a-progress v-if="lane.percent !== null" :percent="lane.percent" size="small" :format="formatPercent"
      :status="row.status === 'failed' ? 'exception' : undefined" />
    <span v-else>{{ lane.value == null ? '待统计' : lane.value.toLocaleString() + ' ' + unit }}<template v-if="active && row.total == null"> · 总量待确定</template></span>
  </div>
</template>

<script setup>
import { computed } from 'vue'
import { rowProgressPercent } from '@/utils/syncProgress.js'
const props = defineProps({ row: { type: Object, required: true }, active: Boolean, unit: String })
const formatPercent = percent => `${percent}%`
const lanes = computed(() => [
  { label: '转换并暂存', value: props.row.processed },
  { label: '目标确认写入', value: props.row.synced },
].map(lane => ({ ...lane, percent: rowProgressPercent(lane.value, props.row.total) })))
</script>

<style scoped>
.sync-record-progress { display: grid; grid-template-columns: 76px minmax(0, 1fr); gap: 6px; align-items: center; font-size: 12px; color: #475569; }
</style>

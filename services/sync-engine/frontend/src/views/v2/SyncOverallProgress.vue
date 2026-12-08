<template>
  <div v-if="percent !== null || active || (showActivity && progress.extraction)" class="sync-overall">
    <div class="sync-overall__label">
      <span v-if="active">{{ stage || (run.status === 'running' ? '等待阶段回报' : '等待执行') }}</span>
      <span v-if="percent !== null">{{ active ? '总进度（估算）' : '总进度' }} {{ percent }}%</span>
    </div>
    <a-progress v-if="percent !== null" size="small" :percent="percent" :show-info="false" />
    <div v-if="showActivity && (active || progress.extraction)" class="sync-overall__activity">
      <span v-if="run.current_stage_detail && run.current_stage_detail !== stage">{{ run.current_stage_detail }}</span>
      <span v-if="progress.apiProgress">{{ progress.apiProgress }}</span>
      <span v-if="progress.extraction">{{ progress.extraction }}</span>
      <span v-if="Number.isFinite(run.source_rows_read)">已读取 {{ run.source_rows_read.toLocaleString() }} 行</span>
      <span v-if="counts('released')">已放行待目标确认 {{ counts('released') }}</span>
      <span v-if="counts('staged')">已转换并暂存 {{ counts('staged') }}</span>
      <span v-if="counts('written')">目标已确认写入 {{ counts('written') }}</span>
    </div>
  </div>
</template>

<script setup>
import { computed } from 'vue'
import { isSyncActive, syncOverviewPercent, syncProgressView } from '@/utils/syncProgress.js'

const props = defineProps({ run: { type: Object, required: true }, showActivity: Boolean })
const percent = computed(() => syncOverviewPercent(props.run))
const active = computed(() => isSyncActive(props.run))
const progress = computed(() => syncProgressView(props.run))
const stage = computed(() => progress.value.label)
function counts(prefix) {
  const objects = props.run[`${prefix}_objects`]
  const relations = props.run[`${prefix}_relations`]
  return [Number.isFinite(objects) && `${objects.toLocaleString()} 个对象`,
    Number.isFinite(relations) && `${relations.toLocaleString()} 条关系`].filter(Boolean).join(' · ')
}
</script>

<style scoped>
.sync-overall { min-width: 0; }
.sync-overall__label { display: flex; flex-wrap: wrap; justify-content: space-between; gap: 2px 8px; font-size: 12px; }
.sync-overall__activity { display: grid; color: #64748b; font-size: 12px; overflow-wrap: anywhere; }
</style>

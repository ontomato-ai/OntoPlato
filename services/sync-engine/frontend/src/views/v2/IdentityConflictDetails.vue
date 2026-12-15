<template>
<section v-if="conflicts?.excluded_object_count" class="batch-detail-section">
          <h4>身份冲突 · 跳过 {{ conflicts.excluded_object_count }} 个对象、{{ conflicts.excluded_relation_count || 0 }} 条关系</h4>
          <a-button size="small" :loading="conflictLoading" @click="fetchConflicts(1)">查看冲突对象</a-button>
          <template v-if="conflictPage">
            <p v-if="!conflictTotal">此历史批次可查看已保留的 {{ conflictItems.length }} 条样例。</p>
            <ul><li v-for="row in conflictItems" :key="`${row.run_id}/${row.class_name}/${row.object_id}`">
              {{ row.class_name }} · {{ row.object_id }} · {{ row.table_name || '未知来源表' }} · 源行 {{ row.first_row_index }} 至 {{ row.last_row_index }} · {{ row.conflict_fields?.join('、') }}
            </li></ul>
            <a-pagination v-if="conflictTotal > 50" :current="conflictPage" :page-size="50" :total="conflictTotal" :show-size-changer="false" @change="fetchConflicts" />
          </template>
          <p v-if="conflictError">读取冲突明细失败，请重试。</p>
        </section>
</template>

<script setup>
import { onBeforeUnmount, ref } from 'vue'
import api from '@/api'
import { unwrap } from './v2Utils.js'
const props = defineProps({ projectId: [Number, String], batchId: [Number, String], conflicts: Object })
const conflictItems = ref([]), conflictPage = ref(0), conflictTotal = ref(0)
const conflictLoading = ref(false), conflictError = ref(false)
let conflictRequest = 0
async function fetchConflicts(page) {
  const token = ++conflictRequest
  conflictLoading.value = true
  conflictError.value = false
  try {
    const result = unwrap(await api.application.getIdentityConflicts(props.projectId, props.batchId, (page - 1) * 50))
    if (token !== conflictRequest) return
    conflictTotal.value = result.total
    conflictItems.value = result.total ? result.items : (props.conflicts?.excluded_objects || [])
    conflictPage.value = page
  } catch {
    if (token === conflictRequest) conflictError.value = true
  } finally {
    if (token === conflictRequest) conflictLoading.value = false
  }
}

onBeforeUnmount(() => { conflictRequest++ })
</script>

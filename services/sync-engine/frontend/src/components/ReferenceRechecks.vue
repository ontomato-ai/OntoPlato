<template>
  <a-button size="small" @click="show">欠关联重查</a-button>
  <a-modal v-model:open="open" title="欠关联重查" :width="950" :footer="null">
    <a-alert v-if="error" type="error" :message="error" show-icon />
    <a-space style="margin-bottom: 12px">
      <span>等待 {{ counts.pending || 0 }} · 待复核 {{ counts.review || 0 }} · 已补齐 {{ counts.resolved || 0 }}</span>
      <a-button size="small" @click="load">刷新</a-button>
    </a-space>
    <a-table :data-source="items" :columns="columns" row-key="id" size="small" table-layout="fixed" :pagination="false">
      <template #bodyCell="{ column, record }">
        <span v-if="column.dataIndex === 'status'">{{ statusLabels[record.status] || record.status }}</span>
        <a-button v-if="column.key === 'action'" size="small" :disabled="!['pending', 'review'].includes(record.status)" @click="retry(record.id)">重查</a-button>
      </template>
    </a-table>
    <a-pagination v-model:current="page" v-model:page-size="pageSize" size="small" :total="total" :show-size-changer="true" :page-size-options="['10', '20', '50', '100']" :show-total="n => `共 ${n} 项`" style="text-align: right; margin-top: 12px" @change="load" />
  </a-modal>
</template>
<script setup>
import { computed, ref } from 'vue'
import { referenceRechecks } from '@/api'
const props = defineProps({ projectId: { type: Number, required: true }, targetId: { type: Number, required: true } })
const open = ref(false), page = ref(1), pageSize = ref(20), counts = ref({}), items = ref([]), error = ref('')
const total = computed(() => Object.values(counts.value).reduce((a, b) => a + Number(b), 0))
const statusLabels = { pending: '等待重查', staged: '待确认', review: '待复核', resolved: '已补齐' }
const columns = [{ title: '来源行', dataIndex: 'row_key', width: 190, ellipsis: true }, { title: '关系', dataIndex: 'relationship_key', width: 170, ellipsis: true }, { title: '状态', dataIndex: 'status', width: 90 }, { title: '次数', dataIndex: 'attempts', width: 60 }, { title: '说明', dataIndex: 'error_message', ellipsis: true }, { title: '操作', key: 'action', width: 80 }]
async function load() {
  try { const value = await referenceRechecks.list(props.projectId, props.targetId, page.value, pageSize.value); counts.value = value.counts; items.value = value.items; error.value = '' }
  catch (e) { error.value = e.message }
}
async function show() { open.value = true; page.value = 1; await load() }
async function retry(id) {
  try { await referenceRechecks.retry(props.projectId, id); await load() }
  catch (e) { error.value = e.message }
}
</script>

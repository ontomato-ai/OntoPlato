<template>
  <section class="excel-table-preview">
    <a-spin v-if="loading" tip="正在读取表格..." />
    <a-result
      v-else-if="error"
      status="warning"
      title="表格预览加载失败"
      :sub-title="error"
    />
    <template v-else>
      <div v-if="sheets.length > 1" class="excel-table-preview__tabs">
        <button
          v-for="(sheet, index) in sheets"
          :key="sheet.name + index"
          type="button"
          class="excel-table-preview__tab"
          :class="{ 'is-active': index === activeSheet }"
          @click="activeSheet = index"
        >
          {{ sheet.name }}
        </button>
      </div>
      <div class="excel-table-preview__scroll">
        <table class="excel-table-preview__grid">
          <tbody>
            <tr
              v-for="(row, rowIndex) in visibleRows"
              :key="rowIndex"
            >
              <th class="excel-table-preview__rownum">{{ rowIndex + 1 }}</th>
              <td
                v-for="(cell, cellIndex) in row"
                :key="cellIndex"
                :class="{ 'is-header': rowIndex === 0 }"
              >
                {{ cell }}
              </td>
            </tr>
          </tbody>
        </table>
      </div>
      <p v-if="truncated" class="excel-table-preview__hint">
        仅展示前 {{ visibleRows.length }} 行 / 100 列，完整内容请下载原文件。
      </p>
    </template>
  </section>
</template>

<script setup>
import { computed, ref, watch } from 'vue'

const props = defineProps({
  fileId: { type: String, default: '' },
})

const loading = ref(false)
const error = ref('')
const sheets = ref([])
const activeSheet = ref(0)

const currentSheet = computed(() => sheets.value[activeSheet.value] || { rows: [] })
const visibleRows = computed(() => (currentSheet.value.rows || []).slice(0, 200))
const truncated = computed(() => (currentSheet.value.rows || []).length > visibleRows.value.length)

async function load() {
  sheets.value = []
  error.value = ''
  if (!props.fileId) {
    error.value = '缺少文件标识，无法预览表格'
    return
  }
  loading.value = true
  try {
    const token = localStorage.getItem('accessToken') || ''
    const response = await fetch(`/api/v1/files/${encodeURIComponent(props.fileId)}/preview-table?limit=200`, {
      headers: token ? { Authorization: 'Bearer ' + token } : {},
    })
    if (!response.ok) throw new Error(`HTTP ${response.status}`)
    const payload = await response.json()
    const data = payload?.data || payload
    sheets.value = Array.isArray(data?.sheets) ? data.sheets : []
    activeSheet.value = 0
  } catch (err) {
    error.value = err?.message || '表格读取失败'
  } finally {
    loading.value = false
  }
}

watch(() => props.fileId, load, { immediate: true })
</script>

<style scoped>
.excel-table-preview { display: flex; flex-direction: column; gap: 8px; min-height: 0; }
.excel-table-preview__tabs { display: flex; gap: 6px; flex-wrap: wrap; }
.excel-table-preview__tab {
  border: 1px solid #e3e3e3; background: #fff; color: #475569;
  border-radius: 6px; padding: 4px 10px; font-size: 12px; cursor: pointer;
}
.excel-table-preview__tab.is-active { border-color: #0869ed; color: #0869ed; background: #f5f9ff; }
.excel-table-preview__scroll { overflow: auto; max-height: 62vh; border: 1px solid #e3e3e3; border-radius: 8px; }
.excel-table-preview__grid { border-collapse: collapse; font-size: 12.5px; }
.excel-table-preview__grid td, .excel-table-preview__grid th {
  border-bottom: 1px solid #eef1f6; border-right: 1px solid #eef1f6;
  padding: 4px 8px; white-space: nowrap; max-width: 320px; overflow: hidden; text-overflow: ellipsis;
}
.excel-table-preview__grid td.is-header { background: #f8fafc; font-weight: 600; position: sticky; top: 0; }
.excel-table-preview__rownum { position: sticky; left: 0; background: #f8fafc; color: #94a3b8; font-weight: 400; }
.excel-table-preview__hint { margin: 0; color: #94a3b8; font-size: 12px; }
</style>

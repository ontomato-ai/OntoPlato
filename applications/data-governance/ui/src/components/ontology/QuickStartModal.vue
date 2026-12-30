<script setup>
import { ref, computed, watch } from 'vue'
import { useDataAccessStore } from '@/stores/data-access'
import { useProjectStore } from '@/stores/project'
import { message } from 'ant-design-vue'
import api from '@/api'
import { isDocumentSource } from '@/utils/documentSource'
import { t as i18nT } from '@/i18n'

const props = defineProps({
  isOpen: {
    type: Boolean,
    default: false
  },
  projectId: {
    type: [String, Number],
    default: null
  },
  // 允许显示的 tab，默认全部。传 ['existing'] 则只显示已有数据来源
  tabs: {
    type: Array,
    default: () => ['file', 'database', 'existing']
  },
  title: {
    type: String,
    default: 'AI 识别本体'
  },
  okText: {
    type: String,
    default: '开始识别'
  },
  description: {
    type: String,
    default: ''
  }
})

const emit = defineEmits(['close', 'start'])

const dataSourceFile = ref(null)
const dbConfig = ref({
  host: '',
  port: '3306',
  username: '',
  password: '',
  database: ''
})

const dataAccessStore = useDataAccessStore()
const projectStore = useProjectStore()

// 获取当前项目 ID
const currentProjectId = computed(() => {
  return props.projectId || projectStore.currentProjectId
})
const dataSourceWorkbenchHref = computed(() => {
  const projectId = currentProjectId.value
  return projectId
    ? `/project/${projectId}/workbench?view=ontology&tab=datasource`
    : '/platform'
})

// 选中状态：{ [dsId]: Set<table_name> }
const selectedTables = ref({})
// 文档型建模源没有表结构，选中数据来源本身即可建模
const selectedDocumentSources = ref(new Set())
// 全选状态：{ [dsId]: boolean }
const dsAllSelected = ref({})
// 展开状态：{ [dsId]: boolean }
const expandedDS = ref({})
// 加载中的表列表：{ [dsId]: boolean }
const dsLoading = ref({})
// 数据来源的表信息：{ [dsId]: Array<{table_name, row_count, domain_tags}> }
const dsTables = ref({})
// 每个数据来源的分页状态
const dsPage = ref({})
const dsPageSize = 15

function setDsPage(dsId, page) { dsPage.value = { ...dsPage.value, [dsId]: page } }
function getDsPage(dsId) { return dsPage.value[dsId] || 1 }

function paginatedTables(dsId) {
  const tables = dsTables.value[dsId] || []
  const page = getDsPage(dsId)
  const start = (page - 1) * dsPageSize
  return tables.slice(start, start + dsPageSize)
}
function totalDsPages(dsId) {
  return Math.ceil((dsTables.value[dsId] || []).length / dsPageSize)
}

// 选择汇总
const selectionSummary = computed(() => {
  const items = []
  for (const dsId of selectedDocumentSources.value) {
    const ds = existingDataSources.value.find(d => String(d.id) === String(dsId))
    items.push({
      dsId,
      dsName: ds?.name || i18nT('数据来源 {0}', [dsId]),
      tableCount: 0,
      totalTables: 0,
      sourceType: 'document_source',
    })
  }
  for (const [dsId, tableSet] of Object.entries(selectedTables.value)) {
    if (tableSet instanceof Set && tableSet.size > 0) {
      const ds = existingDataSources.value.find(d => String(d.id) === String(dsId))
      items.push({
        dsId,
        dsName: ds?.name || i18nT('数据来源 {0}', [dsId]),
        tableCount: tableSet.size,
        totalTables: (dsTables.value[dsId] || []).length,
        sourceType: ds?.type || '',
      })
    }
  }
  return items
})

// 已有数据来源列表（含 observability_summary 统计）
const existingDataSources = computed(() => {
  if (!dataAccessStore.dataSources || dataAccessStore.dataSources.length === 0) {
    return []
  }
  return dataAccessStore.dataSources.map(ds => {
    // 优先使用已加载的表列表长度作为准确计数值
    const loadedCount = (dsTables.value[ds.id] || []).length
    const datasourceCount = ds.table_count || ds.tableCount || 0
    const schemaCount = ds.table_schemas?.tables?.length || ds.table_schemas?.length || 0
    const refreshCount = ds.observability_summary?.latest_schema_refresh?.table_count || 0
    return {
      id: ds.id,
      name: ds.name,
      type: ds.type,
      tags: ds.domain_tags || [],
      table_count: loadedCount || datasourceCount || schemaCount || refreshCount || 0,
      total_rows: 0,  // 后端不返回此字段，保留占位
    }
  })
})

// 标签筛选
const selectedTag = ref(null)
const allTags = computed(() => {
  const tagSet = new Set()
  existingDataSources.value.forEach(ds => {
    (ds.tags || []).forEach(t => tagSet.add(t))
  })
  return Array.from(tagSet)
})

const filteredDataSources = computed(() => {
  if (!selectedTag.value) return existingDataSources.value
  return existingDataSources.value.filter(ds => (ds.tags || []).includes(selectedTag.value))
})

const allFilteredDataSourcesSelected = computed(() => {
  if (!filteredDataSources.value.length) return false
  return filteredDataSources.value.every(ds => {
    const dsId = ds.id
    if (isDocumentSource(ds)) {
      return selectedDocumentSources.value.has(String(dsId))
    }
    const tables = dsTables.value[dsId] || []
    const selected = selectedTables.value[dsId]
    return tables.length > 0 && selected instanceof Set && selected.size === tables.length
  })
})

// 是否有选中任何表
const hasSelectedTables = computed(() => {
  return Object.values(selectedTables.value).some(set => set instanceof Set && set.size > 0)
})

const hasSelectedExistingSources = computed(() => {
  return hasSelectedTables.value || selectedDocumentSources.value.size > 0
})

// 加载状态
const loading = ref(false)
const batchSelecting = ref(false)

const dataSourceType = ref('')

const allDataSourceOptions = [
  { id: 'file', label: i18nT('文件上传'), desc: 'Excel, CSV, JSON' },
  { id: 'database', label: i18nT('数据库'), desc: 'MySQL, PG, Oracle' },
  { id: 'existing', label: i18nT('已有数据来源'), desc: i18nT('项目中已配置的') }
]

const dataSourceOptions = computed(() => 
  allDataSourceOptions.filter(opt => props.tabs.includes(opt.id))
)

// 初始化默认选中第一个可用 tab
watch(() => props.isOpen, (open) => {
  if (open) {
    const first = dataSourceOptions.value[0]
    if (first) dataSourceType.value = first.id
  }
})

const isDataSourceReady = computed(() => {
  if (dataSourceType.value === 'file') return !!dataSourceFile.value
  if (dataSourceType.value === 'existing') return hasSelectedExistingSources.value
  return !!(dbConfig.value.host && dbConfig.value.port && dbConfig.value.username && dbConfig.value.database)
})

const isReadyToStart = computed(() => isDataSourceReady.value && !loading.value && !batchSelecting.value)

// 监听弹窗打开，加载数据来源
watch(() => props.isOpen, async (isOpen) => {
  if (isOpen && currentProjectId.value) {
    await loadDataSources()
  }
})

// 加载数据来源列表
async function loadDataSources() {
  if (!currentProjectId.value) {
    console.warn('No project ID available')
    return
  }

  loading.value = true
  try {
    await dataAccessStore.fetchDataSources(currentProjectId.value)
  } catch (err) {
    console.error('Failed to fetch data sources:', err)
    message.error(i18nT('加载数据来源失败'))
  } finally {
    loading.value = false
  }
}

// 展开/折叠数据来源，获取表信息
async function toggleExpandDS(dsId) {
  if (expandedDS.value[dsId]) {
    expandedDS.value[dsId] = false
    return
  }

  expandedDS.value[dsId] = true
  await loadDatasourceTables(dsId)
}

async function loadDatasourceTables(dsId) {
  const ds = existingDataSources.value.find(d => String(d.id) === String(dsId))
  if (isDocumentSource(ds)) {
    if (!selectedTables.value[dsId]) {
      selectedTables.value[dsId] = new Set()
      selectedTables.value = { ...selectedTables.value }
    }
    return
  }

  if (dsTables.value[dsId]) return // 已加载过

  dsLoading.value[dsId] = true
  try {
    const res = await api.dataAccess.fetchSchemas(dsId, currentProjectId.value)
    const tables = (res?.data?.tables || res?.tables || []).map(t => ({
      table_name: t.table_name || t.name || '',
      row_count: t.row_count ?? t.estimated_rows ?? 0,
      domain_tags: t.domain_tags || []
    }))
    dsTables.value[dsId] = tables

    // 初始化选中状态
    if (!selectedTables.value[dsId]) {
      selectedTables.value[dsId] = new Set()
    }
    if (dsAllSelected.value[dsId] === undefined) {
      dsAllSelected.value[dsId] = false
    }
  } catch (err) {
    console.error(`Failed to fetch schemas for datasource ${dsId}:`, err)
    message.error(i18nT('获取表信息失败'))
  } finally {
    dsLoading.value[dsId] = false
  }
}

// 单个表选中切换
function toggleTableChecked(dsId, tableName, checked) {
  if (!selectedTables.value[dsId]) {
    selectedTables.value[dsId] = new Set()
  }
  const set = selectedTables.value[dsId]
  const nextChecked = typeof checked === 'boolean' ? checked : !set.has(tableName)
  if (nextChecked) {
    set.add(tableName)
  } else {
    set.delete(tableName)
  }
  // 触发响应式更新
  selectedTables.value = { ...selectedTables.value }

  // 同步全选状态
  updateDsAllSelected(dsId)
}

// 获取某个数据来源的某个表是否被选中
function isTableChecked(dsId, tableName) {
  return selectedTables.value[dsId]?.has(tableName) ?? false
}

// 全选/取消全选某个数据来源的所有表
async function toggleDsAllSelected(dsId, checked) {
  const ds = existingDataSources.value.find(d => String(d.id) === String(dsId))
  const nextChecked = typeof checked === 'boolean' ? checked : dsAllSelected.value[dsId] !== true
  if (isDocumentSource(ds)) {
    const next = new Set(selectedDocumentSources.value)
    if (nextChecked) {
      next.add(String(dsId))
    } else {
      next.delete(String(dsId))
    }
    dsAllSelected.value[dsId] = nextChecked
    selectedDocumentSources.value = next
    dsAllSelected.value = { ...dsAllSelected.value }
    return
  }

  if (!expandedDS.value[dsId]) {
    expandedDS.value[dsId] = true
  }
  if (!dsTables.value[dsId]) {
    await loadDatasourceTables(dsId)
  }
  const tables = dsTables.value[dsId] || []
  if (!tables.length) {
    dsAllSelected.value[dsId] = false
    dsAllSelected.value = { ...dsAllSelected.value }
    return
  }

  if (nextChecked) {
    selectedTables.value[dsId] = new Set(tables.map(t => t.table_name))
  } else {
    selectedTables.value[dsId] = new Set()
  }
  dsAllSelected.value[dsId] = nextChecked
  selectedTables.value = { ...selectedTables.value }
  dsAllSelected.value = { ...dsAllSelected.value }
}

async function toggleAllFilteredDataSources() {
  if (!filteredDataSources.value.length || batchSelecting.value) return
  const nextChecked = !allFilteredDataSourcesSelected.value
  batchSelecting.value = true
  try {
    for (const ds of filteredDataSources.value) {
      await toggleDsAllSelected(ds.id, nextChecked)
    }
  } finally {
    batchSelecting.value = false
  }
}

// 更新全选状态（部分选中 = indeterminate）
function updateDsAllSelected(dsId) {
  const ds = existingDataSources.value.find(d => String(d.id) === String(dsId))
  if (isDocumentSource(ds)) {
    dsAllSelected.value[dsId] = selectedDocumentSources.value.has(String(dsId))
    dsAllSelected.value = { ...dsAllSelected.value }
    return
  }

  const tables = dsTables.value[dsId] || []
  if (!tables.length) {
    dsAllSelected.value[dsId] = false
    return
  }
  const set = selectedTables.value[dsId]
  if (!set || set.size === 0) {
    dsAllSelected.value[dsId] = false
  } else if (set.size === tables.length) {
    dsAllSelected.value[dsId] = true
  } else {
    dsAllSelected.value[dsId] = null // indeterminate
  }
  dsAllSelected.value = { ...dsAllSelected.value }
}

// 获取数据来源全选的 indeterminate 状态
function isDsIndeterminate(dsId) {
  return dsAllSelected.value[dsId] === null
}

// 格式化行数
function formatRowCount(n) {
  if (n == null || isNaN(n)) return '-'
  if (n >= 10000) {
    const w = n / 10000
    return w % 1 === 0 ? `${w}w` : `${w.toFixed(1)}w`
  }
  if (n >= 1000) {
    const k = n / 1000
    return k % 1 === 0 ? `${k}k` : `${k.toFixed(1)}k`
  }
  return String(n)
}

// 获取数据来源某表的总行数
function getDSTableRowCount(dsId) {
  const tables = dsTables.value[dsId] || []
  const total = tables.reduce((sum, t) => sum + (t.row_count || 0), 0)
  return total
}

function handleFileChange(e) {
  const file = e.target.files[0]
  if (file) {
    dataSourceFile.value = file
  }
}

function clearAllSelections() {
  selectedTables.value = {}
  selectedDocumentSources.value = new Set()
  dsAllSelected.value = {}
  dsPage.value = {}
}

function closeModal() {
  emit('close')
}

function handleStartModeling() {
  if (!isReadyToStart.value) return

  if (dataSourceType.value === 'existing') {
    // 构建选中表的列表
    const selected = []
    for (const dsId of selectedDocumentSources.value) {
      const ds = existingDataSources.value.find(d => String(d.id) === String(dsId))
      const datasourceId = Number(ds?.id ?? dsId)
      selected.push({
        datasource_id: datasourceId,
        datasource_name: ds?.name || i18nT('数据来源 {0}', [datasourceId]),
        datasource_type: ds?.type || 'document_source',
        tables: []
      })
    }
    for (const [dsId, tableSet] of Object.entries(selectedTables.value)) {
      if (tableSet instanceof Set && tableSet.size > 0) {
        const ds = existingDataSources.value.find(d => String(d.id) === String(dsId))
        const datasourceId = Number(ds?.id ?? dsId)
        selected.push({
          datasource_id: datasourceId,
          datasource_name: ds?.name || i18nT('数据来源 {0}', [datasourceId]),
          datasource_type: ds?.type || '',
          tables: Array.from(tableSet)
        })
      }
    }

    emit('start', {
      dataSource: {
        type: 'existing',
        existingId: selected.length > 0 ? selected[0].datasource_id : null,
        existingIds: selected.map(item => item.datasource_id),
        selectedTables: selected
      }
    })
  } else {
    emit('start', {
      dataSource: {
        type: dataSourceType.value,
        file: dataSourceFile.value,
        existingId: null,
        existingIds: [],
        db: dbConfig.value
      }
    })
  }
}
</script>

<template>
  <a-modal
    :open="isOpen"
    :title="title"
    :width="680"
    :mask-closable="true"
    :ok-text="okText"
    :cancel-text="$t('取消')"
    :ok-button-props="{ disabled: !isReadyToStart, loading: batchSelecting }"
    @ok="handleStartModeling"
    @cancel="closeModal"
  >
    <div class="qsm-body">
      <div
        v-if="description"
        class="qsm-description"
      >
        {{ description }}
      </div>
      <!-- 数据来源类型选择（多个Tab时才显示） -->
      <div
        v-if="dataSourceOptions.length > 1"
        class="qsm-section"
      >
        <div class="qsm-section-title"> {{ $t('选择数据来源') }} </div>
        <div class="qsm-type-grid">
          <div
            v-for="type in dataSourceOptions"
            :key="type.id"
            :class="['qsm-type-card', dataSourceType === type.id ? 'active' : '']"
            @click="dataSourceType = type.id"
          >
            <span class="qsm-type-label">{{ type.label }}</span>
            <span class="qsm-type-desc">{{ type.desc }}</span>
          </div>
        </div>
      </div>

      <!-- 数据来源内容区 -->
      <div class="qsm-content">
        <!-- 文件上传 -->
        <div
          v-if="dataSourceType === 'file'"
          class="qsm-upload"
          @click="$refs.dataSourceInput.click()"
        >
          <input
            ref="dataSourceInput"
            type="file"
            style="display:none"
            accept=".xlsx,.xls,.csv,.json"
            @change="handleFileChange"
          >
          <div
            v-if="!dataSourceFile"
            class="qsm-upload-placeholder"
          >
            <span>{{ $t('点击上传源数据文件（Excel, CSV, JSON）') }}</span>
          </div>
          <div
            v-else
            class="qsm-upload-file"
          >
            <span>{{ dataSourceFile.name }}</span>
            <a-button
              type="text"
              size="small"
              @click.stop="dataSourceFile = null"
            > {{ $t('移除') }} </a-button>
          </div>
        </div>

        <!-- 数据库配置 -->
        <div
          v-else-if="dataSourceType === 'database'"
          class="qsm-db-form"
        >
          <a-form
            layout="vertical"
            size="small"
          >
            <a-row :gutter="12">
              <a-col :span="16">
                <a-form-item :label="$t('主机地址')">
                  <a-input
                    v-model:value="dbConfig.host"
                    placeholder="127.0.0.1"
                  />
                </a-form-item>
              </a-col>
              <a-col :span="8">
                <a-form-item :label="$t('端口')">
                  <a-input
                    v-model:value="dbConfig.port"
                    placeholder="3306"
                  />
                </a-form-item>
              </a-col>
            </a-row>
            <a-row :gutter="12">
              <a-col :span="12">
                <a-form-item :label="$t('用户名')">
                  <a-input
                    v-model:value="dbConfig.username"
                    placeholder="root"
                  />
                </a-form-item>
              </a-col>
              <a-col :span="12">
                <a-form-item :label="$t('密码')">
                  <a-input-password
                    v-model:value="dbConfig.password"
                    :placeholder="$t('密码')"
                  />
                </a-form-item>
              </a-col>
            </a-row>
            <a-form-item :label="$t('数据库名')">
              <a-input
                v-model:value="dbConfig.database"
                :placeholder="$t('请输入库名')"
              />
            </a-form-item>
          </a-form>
        </div>

        <!-- 已有数据来源：支持展开选表 -->
          <div
            v-else
            class="qsm-existing"
          >
          <div
            v-if="allTags.length"
            class="tag-filter"
          >
            <span class="tag-filter-label">{{ $t('按业务域筛选') }}</span>
            <div class="tag-filter-list">
              <button
                :class="['tag-btn', !selectedTag ? 'active' : '']"
                @click="selectedTag = null"
              > {{ $t('全部') }} </button>
              <button
                v-for="tag in allTags"
                :key="tag"
                :class="['tag-btn', selectedTag === tag ? 'active' : '']"
                @click="selectedTag = tag"
              >
                {{ tag }}
              </button>
              </div>
            </div>

            <div
              v-if="filteredDataSources.length"
              class="qsm-bulk-bar"
            >
              <div class="qsm-bulk-copy">
                <span>{{ selectedTag ? $t('当前筛选结果') : $t('全部数据来源') }}</span>
                <strong>{{ filteredDataSources.length }}</strong>
              </div>
              <a-button
                type="text"
                size="small"
                :loading="batchSelecting"
                @click="toggleAllFilteredDataSources"
              >
                {{ allFilteredDataSourcesSelected ? $t('取消全选') : $t('全选数据来源') }}
              </a-button>
            </div>

          <!-- 选择汇总 -->
          <div
            v-if="selectionSummary.length > 0"
            class="qsm-summary-bar"
          >
            <span class="qsm-summary-label">{{ $t('已选：') }}</span>
            <span
              v-for="s in selectionSummary"
              :key="s.dsId"
              class="qsm-summary-chip"
            >
              {{ s.dsName }}{{ s.sourceType === 'document_source' ? $t('（文档）') : $t('（\u007b0\u007d/\u007b1\u007d表）', [s.tableCount, s.totalTables]) }}
            </span>
            <a-button
              type="text"
              size="small"
              @click="clearAllSelections"
            > {{ $t('清空') }} </a-button>
          </div>
          <a-spin :spinning="loading">
            <div
              v-if="filteredDataSources.length === 0 && !loading"
              class="qsm-empty"
            >
              {{ selectedTag ? $t('该标签下暂无数据来源') : $t('暂无数据来源，请先在数据接入模块创建') }}
            </div>

            <div
              v-for="ds in filteredDataSources"
              :key="ds.id"
              class="ds-block"
            >
              <!-- 数据来源行 -->
              <div
                class="ds-row"
                @click="toggleExpandDS(ds.id)"
              >
                <div class="ds-row-left">
                  <a-checkbox
                    :checked="dsAllSelected[ds.id] === true"
                    :indeterminate="isDsIndeterminate(ds.id)"
                    @click.stop
                    @change.stop="e => toggleDsAllSelected(ds.id, e.target.checked)"
                  />
                  <span class="ds-expand-icon">{{ expandedDS[ds.id] ? '▼' : '▶' }}</span>
                  <span class="ds-item-label">{{ ds.name }}</span>
                  <span class="ds-type-badge">{{ ds.type }}</span>
                </div>
                <div class="ds-item-stats">
                  <span
                    v-if="ds.tags && ds.tags.length > 0"
                    class="ds-stats-tags"
                  >
                    <span
                      v-for="(t, idx) in ds.tags.slice(0, 3)"
                      :key="t"
                      class="ds-tag"
                    >{{ t }}</span>
                    <span
                      v-if="ds.tags.length > 3"
                      class="ds-tag ds-tag-more"
                    >+{{ ds.tags.length - 3 }}</span>
                  </span>
                  <span class="ds-stats-count">{{ isDocumentSource(ds) ? $t('文档') : $t('\u007b0\u007d 表', [ds.table_count || 0]) }}</span>
                  <span
                    v-if="dsTables[ds.id]"
                    class="ds-stats-count"
                  >{{ $t('\u007b0\u007d 行', [formatRowCount(getDSTableRowCount(ds.id))]) }}</span>
                </div>
              </div>

              <!-- 展开后的表列表（分页 + max-height） -->
              <div
                v-if="expandedDS[ds.id] && isDocumentSource(ds)"
                class="ds-tables"
              >
                <div class="qsm-empty-small"> {{ $t('文档型建模源无需选择表，选中该数据来源即可开始建模') }} </div>
              </div>
              <div
                v-else-if="expandedDS[ds.id]"
                class="ds-tables"
              >
                <a-spin
                  :spinning="dsLoading[ds.id]"
                  size="small"
                >
                  <div
                    v-if="(dsTables[ds.id] || []).length === 0 && !dsLoading[ds.id]"
                    class="qsm-empty-small"
                  > {{ $t('暂无表信息') }} </div>
                  <div
                    v-else
                    class="ds-tables-scroll"
                  >
                    <div
                      v-for="table in paginatedTables(ds.id)"
                      :key="table.table_name"
                      class="ds-table-row"
                    >
                      <a-checkbox
                        :checked="isTableChecked(ds.id, table.table_name)"
                        @click.stop
                        @change.stop="e => toggleTableChecked(ds.id, table.table_name, e.target.checked)"
                      />
                      <span class="ds-table-name">{{ table.table_name }}</span>
                      <span
                        v-if="table.domain_tags && table.domain_tags.length > 0"
                        class="ds-table-tags"
                      >
                        <span
                          v-for="t in table.domain_tags.slice(0, 2)"
                          :key="t"
                          class="ds-tag ds-tag-sm"
                        >{{ t }}</span>
                        <span
                          v-if="table.domain_tags.length > 2"
                          class="ds-tag ds-tag-sm ds-tag-more"
                        >+{{ table.domain_tags.length - 2 }}</span>
                      </span>
                      <span class="ds-table-rowcount">{{ formatRowCount(table.row_count) }}</span>
                    </div>
                  </div>
                  <div
                    v-if="totalDsPages(ds.id) > 1"
                    class="ds-pagination"
                  >
                    <button
                      :disabled="getDsPage(ds.id) <= 1"
                      @click="setDsPage(ds.id, getDsPage(ds.id)-1)"
                    >
                      ◂
                    </button>
                    <span>{{ getDsPage(ds.id) }} / {{ totalDsPages(ds.id) }}</span>
                    <button
                      :disabled="getDsPage(ds.id) >= totalDsPages(ds.id)"
                      @click="setDsPage(ds.id, getDsPage(ds.id)+1)"
                    >
                      ▸
                    </button>
                  </div>
                </a-spin>
              </div>
            </div>
          </a-spin>
        </div>
      </div>

      <!-- 提示：新增数据来源引导 -->
      <div
        v-if="dataSourceOptions.length === 1 && dataSourceOptions[0].id === 'existing'"
        class="qsm-hint"
      >
        <svg
          width="14"
          height="14"
          viewBox="0 0 24 24"
          fill="none"
          stroke="currentColor"
          stroke-width="2"
        ><circle
          cx="12"
          cy="12"
          r="10"
        /><line
          x1="12"
          y1="16"
          x2="12"
          y2="12"
        /><line
          x1="12"
          y1="8"
          x2="12.01"
          y2="8"
        /></svg>
        <span>{{ $t('如需新增数据来源，请前往') }}<a
          :href="dataSourceWorkbenchHref"
          class="qsm-hint-link"
        >{{ $t('本体工作台的数据来源') }}</a>{{ $t('中添加后再来本体建模') }}</span>
      </div>
    </div>
  </a-modal>
</template>


<style scoped>
.qsm-body { padding: 4px 0; }
.qsm-description {
  margin-bottom: 12px;
  padding: 8px 10px;
  border: 1px solid #e2e8f0;
  background: #f8fafc;
  color: #475569;
  font-size: 12px;
  line-height: 1.6;
}
.qsm-section-title { font-size: 13px; font-weight: 500; color: #434343; margin-bottom: 10px; }
.qsm-type-grid { display: grid; grid-template-columns: repeat(3, 1fr); gap: 10px; margin-bottom: 16px; }
.qsm-type-card {
  padding: 10px 12px; border: 1px solid #e8ecf1; border-radius: 8px;
  cursor: pointer; transition: all 0.15s; text-align: center;
}
.qsm-type-card:hover { border-color: #c7d2fe; }
.qsm-type-card.active { border-color: #4f46e5; background: #f5f3ff; }
.qsm-type-label { display: block; font-size: 13px; font-weight: 500; color: #262626; }
.qsm-type-desc { display: block; font-size: 11px; color: #8c8c8c; margin-top: 2px; }

.qsm-upload {
  border: 1px dashed #d9d9d9; border-radius: 8px; padding: 24px;
  text-align: center; cursor: pointer; transition: border-color 0.2s;
}
.qsm-upload:hover { border-color: #4f46e5; }
.qsm-upload-placeholder { color: #8c8c8c; font-size: 13px; }
.qsm-upload-file { display: flex; align-items: center; justify-content: center; gap: 12px; font-size: 13px; }

.qsm-existing {  }
.tag-filter { margin-bottom: 10px; }
.tag-filter-label { font-size: 12px; color: #8c8c8c; margin-bottom: 6px; display: block; }
.tag-filter-list { display: flex; flex-wrap: wrap; gap: 6px; }
.tag-btn {
  padding: 2px 10px; font-size: 12px; border: 1px solid #e2e8f0;
  border-radius: 10px; background: #fff; color: #64748b; cursor: pointer; transition: all 0.15s;
}
.tag-btn:hover { border-color: #c7d2fe; color: #4f46e5; }
.tag-btn.active { background: #eef2ff; border-color: #4f46e5; color: #4f46e5; font-weight: 500; }
.qsm-bulk-bar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  margin-bottom: 10px;
  padding: 8px 10px;
  border: 1px solid #e2e8f0;
  border-radius: 6px;
  background: #f8fafc;
}
.qsm-bulk-copy {
  display: flex;
  align-items: center;
  gap: 6px;
  min-width: 0;
  font-size: 12px;
  color: #64748b;
}
.qsm-bulk-copy strong {
  color: #4f46e5;
  font-weight: 700;
}

/* 数据来源块 */
.ds-block {
  border: 1px solid #f0f0f0;
  border-radius: 6px;
  margin-bottom: 8px;
  overflow: hidden;
}
.ds-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 10px 12px;
  cursor: pointer;
  transition: background 0.15s;
  gap: 8px;
}
.ds-row:hover { background: #fafafa; }
.ds-row-left {
  display: flex;
  align-items: center;
  gap: 8px;
  min-width: 0;
  flex: 1;
}
.ds-expand-icon {
  font-size: 10px;
  color: #94a3b8;
  width: 12px;
  flex-shrink: 0;
}
.ds-item-label {
  font-size: 13px;
  font-weight: 500;
  color: #262626;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}
.ds-type-badge {
  display: inline-block;
  padding: 1px 6px;
  font-size: 10px;
  background: #f0f5ff;
  color: #4f46e5;
  border-radius: 3px;
  flex-shrink: 0;
}

/* 数据来源统计 */
.ds-item-stats {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-shrink: 0;
}
.ds-stats-tags {
  display: flex;
  align-items: center;
  gap: 3px;
}
.ds-stats-count {
  font-size: 12px;
  color: #8c8c8c;
  white-space: nowrap;
}
.ds-tag {
  display: inline-block;
  padding: 1px 6px;
  font-size: 10px;
  background: #f0f5ff;
  color: #4f46e5;
  border-radius: 3px;
}
.ds-tag-sm {
  font-size: 9px;
  padding: 1px 5px;
}
.ds-tag-more {
  background: #fafafa;
  color: #94a3b8;
}

/* 展开的表列表 */
.ds-tables {
  border-top: 1px solid #f5f5f5;
  background: #fafbfc;
  padding: 4px 0;
}
.ds-table-row {
  display: flex;
  align-items: center;
  padding: 7px 12px 7px 36px;
  gap: 8px;
  transition: background 0.1s;
}
.ds-table-row:hover { background: #f0f2f5; }
.ds-table-name {
  font-size: 13px;
  color: #262626;
  flex: 1;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.ds-table-tags {
  display: flex;
  align-items: center;
  gap: 3px;
  flex-shrink: 0;
}
.ds-table-rowcount {
  font-size: 11px;
  color: #94a3b8;
  flex-shrink: 0;
  min-width: 40px;
  text-align: right;
}

.qsm-empty { text-align: center; padding: 20px; color: #94a3b8; font-size: 13px; }
.qsm-empty-small { text-align: center; padding: 12px; color: #94a3b8; font-size: 12px; }

/* 选中汇总条 */
.qsm-summary-bar { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; padding: 8px 12px; background: #f5f3ff; border-radius: 6px; margin-bottom: 10px; }
.qsm-summary-label { font-size: 12px; color: #4f46e5; font-weight: 500; }
.qsm-summary-chip { font-size: 11px; background: #eef2ff; color: #4338ca; padding: 2px 8px; border-radius: 8px; }

/* 表列表滚动容器 */
.ds-tables-scroll { max-height: 280px; overflow-y: auto; }

/* 分页 */
.ds-pagination { display: flex; align-items: center; justify-content: center; gap: 8px; padding: 8px 0; border-top: 1px solid #f0f0f0; }
.ds-pagination button { padding: 2px 8px; border: 1px solid #e2e8f0; background: #fff; border-radius: 4px; cursor: pointer; color: #64748b; font-size: 12px; }
.ds-pagination button:disabled { opacity: 0.4; cursor: not-allowed; }
.ds-pagination button:hover:not(:disabled) { border-color: #4f46e5; color: #4f46e5; }
.ds-pagination span { font-size: 11px; color: #94a3b8; }

/* 提示 */
.qsm-hint { display: flex; align-items: center; gap: 6px; padding: 10px 12px; margin-top: 8px; background: #eff6ff; border: 1px solid #bfdbfe; border-radius: 8px; font-size: 12px; color: #1e40af; }
.qsm-hint svg { color: #3b82f6; flex-shrink: 0; }
.qsm-hint-link { color: #4f46e5; font-weight: 500; }
.qsm-hint-link:hover { text-decoration: underline; }
</style>

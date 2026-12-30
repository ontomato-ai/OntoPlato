<script setup>
import { computed, ref, watch } from 'vue'
import { DeleteOutlined, EditOutlined, PlusOutlined, ReloadOutlined } from '@ant-design/icons-vue'
import api from '@/api'
import WorkbenchManagedRowEditorModal from './WorkbenchManagedRowEditorModal.vue'
import { useManagedRowRevisionRepair } from './useManagedRowRevisionRepair.js'
import { t } from '@/i18n'

const props = defineProps({
  open: { type: Boolean, default: false },
  canManage: { type: Boolean, default: false },
  projectId: { type: Number, default: 0 },
  datasourceId: { type: Number, default: 0 },
  tableName: { type: String, default: '' },
  columns: { type: Array, default: () => [] },
})

const emit = defineEmits(['changed'])
const loading = ref(false)
const saving = ref(false)
const error = ref('')
const rows = ref([])
const page = ref(1)
const pageSize = ref(20)
const total = ref(0)
const dataRevisionId = ref(0)
const editorOpen = ref(false)
const editorMode = ref('create')
const editingRow = ref(null)

const normalizedColumns = computed(() => (props.columns || []).map((column, index) => {
  const key = String(column.key || column.name || column.fieldName || column.field_name || `field_${index}`)
  const rawType = String(column.type || column.fieldType || column.field_type || '').toLowerCase()
  const kind = rawType.includes('bool')
    ? 'boolean'
    : rawType.includes('json')
      ? 'json'
      : /int|numeric|decimal|double|float|real/.test(rawType)
        ? 'number'
        : 'text'
  return {
    key,
    label: column.label || column.alias || column.fieldAlias || column.name || column.fieldName || key,
    required: Boolean(column.required || column.nullable === false),
    kind,
  }
}))

// 2026-10-14 用户要求：**去掉行级"有没有问题"的判定展示**（「状态」列 + 问题筛选 + 单元格问题高亮）。
// 理由：抽取类数据来源几乎每行都被判"有问题"，既没有指导意义，又把预览弄得很吵；该判定一直没有做好。
// 行级校验本身仍服务于文件准入与写入校验（后端 validate_row_values），这里只是不再展示。
const emptyText = computed(() => (loading.value ? t('正在读取托管数据...') : t('暂无托管数据。')))

const tableColumns = computed(() => [
  ...normalizedColumns.value.map(column => ({
    title: column.label,
    dataIndex: ['row_data', column.key],
    key: column.key,
    width: 200,
    ellipsis: true,
    customHeaderCell: () => ({ class: 'preview-th--bounded' }),
    customCell: () => ({ class: 'preview-cell--bounded' }),
  })),
  { title: t('版本'), dataIndex: 'row_version', key: 'row_version', width: 72 },
  ...(props.canManage ? [{ title: t('操作'), key: 'actions', fixed: 'right', width: 112 }] : []),
])

function valueAt(row, key) {
  const value = row?.row_data?.[key]
  if (value === null || value === undefined) return '-'
  if (typeof value === 'object') return JSON.stringify(value)
  return String(value)
}

// 表格单元格最大布局约束：内容过长时只在单元格内单行截断，悬浮提示查看完整内容
const CELL_TEXT_MAX = 300
const CELL_TITLE_MAX = 2000

function capCellText(text, maxLength) {
  if (text.length <= maxLength) return text
  return t('{0}…（内容过长已截断，共 {1} 字符）', [text.slice(0, maxLength), text.length])
}

function unwrap(response) {
  return response?.data || response || {}
}

async function loadRows() {
  if (!props.open || !props.projectId || !props.datasourceId || !props.tableName) return
  loading.value = true
  error.value = ''
  try {
    const body = unwrap(await api.dataAccess.listManagedRows(props.datasourceId, props.tableName, {
      project_id: props.projectId,
      page: page.value,
      page_size: pageSize.value,
    }))
    rows.value = Array.isArray(body.items) ? body.items : []
    total.value = Number(body.total_count || 0)
    dataRevisionId.value = Number(body.data_revision_id || 0)
  } catch (err) {
    rows.value = []
    error.value = err?.response?.data?.detail?.message || err?.response?.data?.detail || err?.message || t('托管数据加载失败')
  } finally {
    loading.value = false
  }
}

function openCreate() {
  error.value = ''
  editorMode.value = 'create'
  editingRow.value = null
  editorOpen.value = true
}

function openEdit(row) {
  error.value = ''
  editorMode.value = 'edit'
  editingRow.value = row
  editorOpen.value = true
}

function idempotencyKey(prefix) {
  return `${prefix}:${props.datasourceId}:${props.tableName}:${Date.now()}:${Math.random().toString(16).slice(2)}`
}

async function submitRow(values) {
  saving.value = true
  error.value = ''
  try {
    if (editorMode.value === 'edit' && editingRow.value) {
      const previous = editingRow.value.row_data || {}
      const patch = Object.fromEntries(Object.entries(values).filter(([key, value]) => (
        JSON.stringify(previous[key]) !== JSON.stringify(value)
      )))
      if (!Object.keys(patch).length) {
        editorOpen.value = false
        saving.value = false
        return
      }
      await api.dataAccess.updateManagedRow(props.datasourceId, props.tableName, editingRow.value.row_key, {
        project_id: props.projectId,
        patch,
        expected_row_version: Number(editingRow.value.row_version || 1),
        idempotency_key: idempotencyKey('update'),
      })
    } else {
      await api.dataAccess.createManagedRow(props.datasourceId, props.tableName, {
        project_id: props.projectId,
        values,
        expected_data_revision: dataRevisionId.value,
        idempotency_key: idempotencyKey('insert'),
      })
    }
    editorOpen.value = false
    emit('changed')
    await loadRows()
  } catch (err) {
    error.value = err?.response?.data?.detail?.message || err?.response?.data?.detail || err?.message || t('托管数据保存失败')
  } finally {
    saving.value = false
  }
}

async function removeRow(row) {
  if (!row?.row_key) return
  saving.value = true
  error.value = ''
  try {
    await api.dataAccess.deleteManagedRow(props.datasourceId, props.tableName, row.row_key, {
      project_id: props.projectId,
      expected_row_version: Number(row.row_version || 1),
      idempotency_key: idempotencyKey('delete'),
    })
    emit('changed')
    if (rows.value.length === 1 && page.value > 1) page.value -= 1
    await loadRows()
  } catch (err) {
    error.value = err?.response?.data?.detail?.message || err?.response?.data?.detail || err?.message || t('托管数据删除失败')
  } finally {
    saving.value = false
  }
}

function changePage(nextPage, nextPageSize = pageSize.value) {
  page.value = nextPage
  pageSize.value = nextPageSize
  void loadRows()
}

const {
  open: repairOpen, loading: repairLoading, applying: repairApplying,
  preview: repairPreview, result: repairResult, reason: repairReason, error: repairError,
  canApply: canRepair, start: startRepair, refresh: refreshRepair, confirm: confirmRepair, close: closeRepair,
} = useManagedRowRevisionRepair({
  preview: api.dataAccess.previewManagedRowRevisionRepair,
  apply: api.dataAccess.applyManagedRowRevisionRepair,
  onApplied: () => {
    emit('changed')
    void loadRows()
  },
})

const repairErrorMessage = computed(() => repairError.value?.response?.status === 409
  ? t('修复预览已失效，请重新预览后再确认。')
  : repairError.value?.message || t('托管数据行修订检查或修复失败。'))

function describeRepairBlocker(code) {
  if (code === 'source_revision_pointer_mismatch') {
    return t('来源当前修订（{0}）与最新已接受修订（{1}）不一致。', [
      repairPreview.value.current_data_revision_id ?? '-', repairPreview.value.latest_accepted_revision_id ?? '-',
    ])
  }
  if (code === 'source_pending_approval') {
    return t('此数据来源有 {0} 个待审批的变更批次，请先处理。', [repairPreview.value.pending_approval_count])
  }
  return t('修复受阻（{0}）。', [code])
}

function openRepair() {
  if (!props.open || !props.canManage || !props.projectId || !props.datasourceId || !props.tableName || saving.value || editorOpen.value) return
  void startRepair({ projectId: props.projectId, datasourceId: props.datasourceId, tableName: props.tableName })
}

watch(
  [() => props.open, () => props.canManage, () => props.projectId, () => props.datasourceId, () => props.tableName],
  closeRepair,
  { flush: 'sync' },
)

watch(
  () => [props.open, props.projectId, props.datasourceId, props.tableName, props.columns],
  () => {
    page.value = 1
    if (props.open) void loadRows()
  },
  { deep: true, immediate: true },
)
</script>

<template>
  <section class="managed-data-grid">
    <header class="managed-data-grid__toolbar">
      <div>
        <strong>{{ $t('托管数据') }}</strong>
        <span class="managed-data-grid__meta">{{ $t('Data Revision \u007b0\u007d · \u007b1\u007d 行', [dataRevisionId || '-', total]) }}</span>
      </div>
      <div class="managed-data-grid__actions">
        <a-tooltip :title="$t('重新加载托管数据')">
          <a-button
            shape="circle"
            :loading="loading"
            :aria-label="$t('重新加载托管数据')"
            @click="loadRows"
          >
            <ReloadOutlined />
          </a-button>
        </a-tooltip>
        <a-button
          v-if="canManage"
          :disabled="saving || editorOpen || !projectId || !datasourceId || !tableName"
          @click="openRepair"
        >{{ $t('检查行修订') }}</a-button>
        <a-button
          v-if="canManage"
          type="primary"
          :disabled="!normalizedColumns.length"
          @click="openCreate"
        >
          <PlusOutlined />{{ $t('新增行') }} </a-button>
        <span v-else class="managed-data-grid__readonly">{{ $t('只读访问') }}</span>
      </div>
    </header>
    <div class="managed-data-grid__filters">
      <span>{{ $t('这里只展示托管数据本身；行级"有没有问题"的判定已移除（对抽取类数据来源没有指导意义）。') }}</span>
    </div>
    <a-alert
      v-if="error"
      type="error"
      show-icon
      :message="error"
    />
    <a-table
      :columns="tableColumns"
      :data-source="rows"
      :loading="loading"
      :locale="{ emptyText }"
      :pagination="{ current: page, pageSize, total, showSizeChanger: true, pageSizeOptions: ['20', '50', '100', '200'] }"
      :scroll="{ x: 'max-content', y: 'calc(100vh - 390px)' }"
      table-layout="fixed"
      row-key="row_key"
      size="small"
      @change="(pagination) => changePage(pagination.current, pagination.pageSize)"
    >
      <template #bodyCell="{ column, record }">
        <template v-if="column.key === 'actions' && canManage">
          <a-space>
            <a-button
              type="text"
              size="small"
              :aria-label="$t('编辑托管数据行')"
              @click="openEdit(record)"
            >
              <EditOutlined />
            </a-button>
            <a-popconfirm
              :title="$t('确认标记删除此行？')"
              :ok-text="$t('删除')"
              :cancel-text="$t('取消')"
              @confirm="removeRow(record)"
            >
              <a-button
                type="text"
                danger
                size="small"
                :aria-label="$t('删除托管数据行')"
              >
                <DeleteOutlined />
              </a-button>
            </a-popconfirm>
          </a-space>
        </template>
        <template v-else-if="column.key === 'row_version'">
          {{ record.row_version || '-' }}
        </template>
        <template v-else-if="column.key !== 'row_version'">
          <span
            class="managed-data-grid__cell"
            :title="capCellText(valueAt(record, column.key), CELL_TITLE_MAX)"
          >{{ capCellText(valueAt(record, column.key), CELL_TEXT_MAX) }}</span>
        </template>
      </template>
    </a-table>
    <WorkbenchManagedRowEditorModal
      v-model:open="editorOpen"
      :mode="editorMode"
      :columns="normalizedColumns"
      :row="editingRow"
      :saving="saving"
      :error="error"
      @submit="submitRow"
    />
    <a-modal
      :open="repairOpen"
      :title="$t('托管数据行修订')"
      :closable="!repairApplying"
      :keyboard="!repairApplying"
      :mask-closable="false"
      @cancel="closeRepair"
    >
      <a-spin :spinning="repairLoading">
        <div class="managed-data-grid__repair">
          <div><strong>{{ tableName }}</strong></div>
          <a-alert v-if="repairError" type="error" show-icon :message="repairErrorMessage" />
          <a-alert
            v-if="repairResult"
            type="success"
            show-icon
            :message="$t('已为 {0} 行补登记修订，新的数据修订为 {1}。', [repairResult.updated_row_count, repairResult.data_revision_id])"
          />
          <template v-else-if="repairPreview">
            <a-descriptions size="small" bordered :column="1">
              <a-descriptions-item :label="$t('活动行')">{{ repairPreview.active_row_count }}</a-descriptions-item>
              <a-descriptions-item :label="$t('待补登记修订的行')">{{ repairPreview.missing_row_revision_count }}</a-descriptions-item>
            </a-descriptions>
            <a-alert
              v-if="repairPreview.blockers?.length"
              type="error"
              show-icon
              :message="$t('当前无法修复')"
            >
              <template #description>
                <ul class="managed-data-grid__repair-blockers">
                  <li v-for="blocker in repairPreview.blockers" :key="blocker">{{ describeRepairBlocker(blocker) }}</li>
                </ul>
              </template>
            </a-alert>
            <a-alert
              v-else-if="repairPreview.missing_row_revision_count === 0"
              type="info"
              show-icon
              :message="$t('当前表没有缺失行修订，无需修复。')"
            />
          </template>
          <a-alert
            v-if="repairResult?.requires_full_rebaseline || (!repairResult && repairPreview?.requires_full_rebaseline)"
            type="warning"
            show-icon
            :message="$t('需要全量重建同步基线')"
            :description="$t('修复仅补登记行修订。请在数据发布中用修复后的来源重新预检，并对受影响范围执行全量同步。')"
          />
          <label v-if="!repairResult && repairPreview?.can_apply" class="managed-data-grid__repair">
            <span>{{ $t('修复原因（必填，将记录在审计日志中）') }}</span>
            <a-textarea v-model:value="repairReason" :rows="3" :maxlength="2000" :disabled="repairApplying" />
          </label>
        </div>
      </a-spin>
      <template #footer>
        <a-button :disabled="repairApplying" @click="closeRepair">{{ $t('关闭') }}</a-button>
        <template v-if="!repairResult">
          <a-button :disabled="repairApplying" :loading="repairLoading" @click="refreshRepair">{{ $t('重新预览') }}</a-button>
          <a-button type="primary" :disabled="!canRepair" :loading="repairApplying" @click="confirmRepair">
            {{ $t('确认修复') }}
          </a-button>
        </template>
      </template>
    </a-modal>
  </section>
</template>

<style scoped>
/* 单一隐式列默认按内容撑宽：表格会整体超出抽屉、横向滚动落到抽屉体上，
   固定右列（操作）失去内部滚动视口而无法贴边。用 minmax(0, 1fr) 约束列宽，
   让 a-table 自建水平滚动视口，与原始源预览表格的固定列行为一致。 */
.managed-data-grid { display: grid; gap: 12px; min-width: 0; grid-template-columns: minmax(0, 1fr); }
.managed-data-grid__toolbar { display: flex; align-items: center; justify-content: space-between; gap: 12px; flex-wrap: wrap; }
.managed-data-grid__toolbar > div:first-child { display: grid; gap: 3px; min-width: 0; }
.managed-data-grid__meta { color: #64748b; font-size: 12px; overflow-wrap: anywhere; }
.managed-data-grid__actions { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
.managed-data-grid__repair { display: grid; gap: 12px; overflow-wrap: anywhere; }
.managed-data-grid__repair-blockers { margin: 0; padding-inline-start: 20px; }
.managed-data-grid__readonly { color: #64748b; font-size: 12px; }
.managed-data-grid__filters { display: flex; align-items: center; gap: 10px; color: #64748b; font-size: 12px; }
.managed-data-grid__cell { display: block; max-width: 220px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
/* 字段列最大布局约束：列头与单元格都限制最大宽度，防止超长内容无限横向扩展 */
:deep(.preview-th--bounded),
:deep(.preview-cell--bounded) { max-width: 260px; }
</style>

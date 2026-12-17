<template>
  <div class="ingestion-wizard" :aria-label="$t('接入计划向导')">
    <div class="ingestion-wizard-toolbar">
      <div class="ingestion-wizard-legend">
        <span class="legend-item"><i class="dot is-import" />{{ $t('导入为表') }}</span>
        <span class="legend-item"><i class="dot is-corpus" />{{ $t('语义语料') }}</span>
        <span class="legend-item"><i class="dot is-discard" />{{ $t('丢弃') }}</span>
        <span class="legend-hint">{{ $t('AI 已预分析生成草稿，可直接确认或逐项微调；表头行/数据起始行用行号选择。') }}</span>
      </div>
      <div class="ingestion-wizard-actions">
        <a-button
          size="small"
          type="text"
          :disabled="submitting"
          :title="$t('放弃当前微调，还原为 AI 生成的原始草稿')"
          @click="applyAiDraft"
        >{{ $t('还原 AI 草稿') }}</a-button>
        <a-button size="small" type="primary" :loading="submitting" @click="submitPlan">{{ $t('确认并继续') }}</a-button>
      </div>
    </div>

    <div class="ingestion-wizard-body">
      <!-- 左栏：Sheet 清单 -->
      <aside class="ingestion-wizard-sheets">
        <p class="wizard-col-title">Sheet（{{ sheets.length }}）</p>
        <div
          v-for="(sheet, index) in sheets"
          :key="sheet.sheet_name"
          class="sheet-row"
          :class="{ active: activeSheetIndex === index }"
          @click="activeSheetIndex = index"
        >
          <div class="sheet-row-main">
            <span class="sheet-row-name" :title="sheet.sheet_name">{{ sheet.sheet_name }}</span>
            <a-tag :color="dispositionColor(sheet.disposition)" class="sheet-row-tag">
              {{ dispositionLabel(sheet.disposition) }}
            </a-tag>
          </div>
          <small v-if="sheet.disposition === 'import'" class="sheet-row-meta">
            {{ $t('\u007b0\u007d 行 · \u007b1\u007d 列', [sheet.row_estimate ?? '-', (sheet.fields || []).filter(f => f.include).length]) }} </small>
        </div>
      </aside>

      <!-- 中栏：预览 + 表头/数据起始行 -->
      <section class="ingestion-wizard-preview">
        <template v-if="activeSheet">
          <div class="preview-head">
            <div>
              <strong>{{ activeSheet.sheet_name }}</strong>
              <a-select
                v-model:value="activeSheet.disposition"
                size="small"
                class="disposition-select"
                :options="dispositionOptions"
                @change="onDispositionChange(activeSheet)"
              />
            </div>
            <div class="preview-row-config">
              <label>{{ $t('表头行') }} <a-input-number v-model:value="activeSheet.header_row" :min="1" :max="Math.max(activeSheet.header_row, 40)" size="small" />
              </label>
              <label>{{ $t('数据起始行') }} <a-input-number v-model:value="activeSheet.data_start_row" :min="2" :max="Math.max(activeSheet.data_start_row, 41)" size="small" />
              </label>
              <label v-if="activeSheet.disposition === 'import'">{{ $t('表中文名') }} <a-input v-model:value="activeSheet.display_name" size="small" class="display-name-input" />
              </label>
            </div>
          </div>
          <div class="preview-table-wrap">
            <table class="preview-table">
              <thead>
                <tr>
                  <th class="row-no">#</th>
                  <th
                    v-for="(cell, cIndex) in previewColumns"
                    :key="cIndex"
                    :class="{ 'is-header': headerRowIndex === cIndex }"
                  >
                    {{ cell }}
                  </th>
                </tr>
              </thead>
              <tbody>
                <tr
                  v-for="(row, rIndex) in previewRows"
                  :key="rIndex"
                  :class="{
                    'is-header-row': rIndex === headerRowIndex,
                    'is-data-row': rIndex >= (activeSheet.data_start_row - 1),
                  }"
                >
                  <td class="row-no">
                    <button
                      v-if="rIndex !== headerRowIndex"
                      type="button"
                      class="row-set-header"
                      :title="$t('点击将这一行设为表头')"
                      @click="setHeaderRow(rIndex + 1)"
                    >
                      {{ rIndex + 1 }}
                    </button>
                    <span v-else class="row-header-badge" :title="$t('当前表头行')">{{ $t('表头') }}</span>
                  </td>
                  <td v-for="(cell, cIndex) in previewColumns" :key="cIndex">{{ row[cIndex] ?? '' }}</td>
                </tr>
              </tbody>
            </table>
          </div>
        </template>
        <div v-else class="preview-empty">{{ $t('选择左侧 Sheet 查看预览') }}</div>
      </section>

      <!-- 右栏：字段配置 -->
      <aside class="ingestion-wizard-fields">
        <template v-if="activeSheet && activeSheet.disposition === 'import'">
          <p class="wizard-col-title"> {{ $t('字段配置') }} <span class="field-count">{{ $t('\u007b0\u007d 列', [activeSheet.fields.length]) }}</span>
          </p>
          <div class="field-list">
            <div v-for="field in activeSheet.fields" :key="field.source_name" class="field-row">
              <div class="field-row-main">
                <a-switch
                  :checked="field.include"
                  size="small"
                  :disabled="submitting"
                  @change="value => { field.include = value }"
                />
                <span class="field-name" :title="field.source_name">{{ field.source_name }}</span>
                <a-select
                  :value="field.data_type"
                  size="small"
                  class="field-type"
                  :options="typeOptions"
                  :disabled="!field.include || submitting"
                  @change="value => { field.data_type = value }"
                />
              </div>
              <div class="field-row-sub">
                <a-checkbox
                  :checked="field.is_primary_key"
                  :disabled="!field.include || submitting"
                  @change="event => { field.is_primary_key = event.target.checked }"
                > {{ $t('主键') }} </a-checkbox>
              </div>
            </div>
          </div>
          <p class="field-hint">{{ $t('「主键」可多选（组合键）；被排除的字段不会导入，也不参与后续建模、映射与质量评估。') }}</p>
        </template>
        <div v-else-if="activeSheet" class="fields-empty"> {{ $t('该 Sheet 不落业务表，无需配置字段。') }} </div>
      </aside>
    </div>
  </div>
</template>

<script setup>
import { computed, reactive, ref, watch } from 'vue'
import { t } from '@/i18n'

const props = defineProps({
  plan: { type: Object, default: () => ({ sheets: [] }) },
  preview: { type: Object, default: () => ({}) },
  submitting: { type: Boolean, default: false },
})

const emit = defineEmits(['submit'])

const DISPOSITION_LABELS = {
  import: t('导入为表'),
  semantic_corpus: t('语义语料'),
  discard: t('丢弃'),
}
const DISPOSITION_COLORS = {
  import: 'green',
  semantic_corpus: 'geekblue',
  discard: 'default',
}
const dispositionOptions = Object.entries(DISPOSITION_LABELS).map(([value, label]) => ({ value, label }))
const typeOptions = ['varchar', 'text', 'int', 'bigint', 'double', 'decimal', 'date', 'timestamp', 'boolean'].map(value => ({ value, label: value }))

const sheets = reactive([])
const activeSheetIndex = ref(0)
const activeSheet = computed(() => sheets[activeSheetIndex.value] || null)

function cloneSheet(sheet = {}) {
  return {
    sheet_name: String(sheet.sheet_name || ''),
    disposition: String(sheet.disposition || 'import'),
    role: String(sheet.role || 'business_data'),
    header_row: Number(sheet.header_row || 1),
    data_start_row: Number(sheet.data_start_row || 2),
    display_name: String(sheet.display_name || sheet.sheet_name || ''),
    row_estimate: Number(sheet.row_estimate || 0),
    fields: (Array.isArray(sheet.fields) ? sheet.fields : []).map(field => ({
      source_name: String(field.source_name || ''),
      include: field.include !== false,
      is_primary_key: Boolean(field.is_primary_key),
      data_type: String(field.data_type || 'varchar'),
      display_name: String(field.display_name || ''),
    })),
  }
}

function loadPlan(plan = {}) {
  sheets.splice(0, sheets.length, ...((plan.sheets || []).map(cloneSheet)))
  activeSheetIndex.value = 0
}

watch(() => props.plan, value => loadPlan(value), { immediate: true, deep: true })

// 预览行：从 evidence.preview 里取当前选中 Sheet 的原始行数据
const previewRows = computed(() => {
  const name = activeSheet.value?.sheet_name || ''
  const rows = props.preview?.[name]
  return Array.isArray(rows) ? rows : []
})
const headerRowIndex = computed(() => (activeSheet.value ? Number(activeSheet.value.header_row || 1) - 1 : 0))
const previewColumns = computed(() => {
  if (!previewRows.value.length) return []
  const header = previewRows.value[headerRowIndex.value] || []
  return header.map((_cell, index) => {
    const field = activeSheet.value?.fields?.[index]
    return field?.source_name || (header[index] !== undefined && header[index] !== '' ? header[index] : t('列{0}', [index + 1]))
  })
})

// 表头行/数据起始行改变后，用新的表头行重新提取字段名，保留用户已做的
// 字段取舍/主键/类型设置，避免「改了表头行但字段列表还是旧字段名」。
function rebuildFieldsFromHeader() {
  const sheet = activeSheet.value
  if (!sheet || sheet.disposition !== 'import') return
  const header = previewRows.value[headerRowIndex.value] || []
  if (!header.length) return
  const oldFields = Array.isArray(sheet.fields) ? sheet.fields : []
  sheet.fields = header.map((cell, index) => {
    const old = oldFields[index]
    const raw = cell === undefined || cell === null ? '' : String(cell).trim()
    return {
      source_name: raw || (old && old.source_name) || t('列{0}', [index + 1]),
      include: old ? old.include !== false : true,
      is_primary_key: old ? Boolean(old.is_primary_key) : false,
      data_type: old && old.data_type ? old.data_type : 'varchar',
      display_name: old && old.display_name ? old.display_name : '',
    }
  })
}

function setHeaderRow(rowNumber) {
  const sheet = activeSheet.value
  if (!sheet) return
  sheet.header_row = Number(rowNumber)
  if (Number(sheet.data_start_row || 2) <= Number(rowNumber)) {
    sheet.data_start_row = Number(rowNumber) + 1
  }
}

// 表头行变化（点选或数字输入）时：自动保证数据起始行 > 表头行，并重新提取字段名
watch(
  () => activeSheet.value?.header_row,
  (newHeader) => {
    const sheet = activeSheet.value
    if (!sheet) return
    const header = Number(newHeader || 1)
    if (Number(sheet.data_start_row || 2) <= header) {
      sheet.data_start_row = header + 1
    }
    rebuildFieldsFromHeader()
  },
)

function onDispositionChange() {
  // 切到「丢弃/语义语料」时不需要字段配置；保持现状即可
}

function togglePrimaryKey(field) {
  field.is_primary_key = !field.is_primary_key
}

function applyAiDraft() {
  loadPlan(props.plan)
}

function submitPlan() {
  const payload = {
    contract: 'ingestion_plan_v1',
    sheets: sheets.map(sheet => ({
      sheet_name: sheet.sheet_name,
      disposition: sheet.disposition,
      role: sheet.role,
      header_row: Number(sheet.header_row || 1),
      data_start_row: Number(sheet.data_start_row || 2),
      display_name: sheet.display_name,
      row_estimate: Number(sheet.row_estimate || 0),
      fields: sheet.fields.map(field => ({
        source_name: field.source_name,
        include: field.include,
        is_primary_key: field.is_primary_key,
        data_type: field.data_type,
        display_name: field.display_name,
      })),
    })),
  }
  emit('submit', payload)
}

function dispositionLabel(value = 'import') {
  return DISPOSITION_LABELS[value] || value
}
function dispositionColor(value = 'import') {
  return DISPOSITION_COLORS[value] || 'default'
}

defineExpose({ loadPlan, sheets })
</script>

<style scoped>
.ingestion-wizard {
  display: flex;
  flex-direction: column;
  gap: 12px;
  min-height: 420px;
}
.ingestion-wizard-toolbar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  flex-wrap: wrap;
}
.ingestion-wizard-legend {
  display: flex;
  align-items: center;
  gap: 12px;
  flex-wrap: wrap;
  color: #5b6472;
  font-size: 12px;
}
.legend-item {
  display: inline-flex;
  align-items: center;
  gap: 4px;
}
.legend-item .dot {
  width: 8px;
  height: 8px;
  border-radius: 50%;
  display: inline-block;
}
.dot.is-import { background: #52c41a; }
.dot.is-corpus { background: #2f54eb; }
.dot.is-discard { background: #bfbfbf; }
.legend-hint { color: #8c94a3; }
.ingestion-wizard-actions { display: flex; gap: 8px; }

.ingestion-wizard-body {
  display: flex;
  gap: 12px;
  align-items: stretch;
  /* 三栏等高：高度随内容（通常左栏 Sheet 清单最高）自适应并设上下限。
     用 flex 而非 grid：grid 的单行 auto 轨道由内容撑高，容器 max-height +
     overflow:hidden 只会裁掉超出部分，子项 overflow:auto 无法触发滚动；
     flex 的 align-items:stretch 会把子项高度压到容器可用高度内，配合子项
     min-height:0 + overflow:auto 才能在内容超高时独立垂直滚动。 */
  min-height: 420px;
  max-height: calc(100vh - 260px);
  border: 1px solid #eef0f4;
  border-radius: 8px;
  overflow: hidden;
}
.ingestion-wizard-sheets {
  flex: 0 0 220px;
  min-width: 0;
  background: #f7f8fa;
  padding: 10px;
  overflow: auto;
  min-height: 0;
}
.ingestion-wizard-fields {
  flex: 0 0 260px;
  min-width: 0;
  background: #f7f8fa;
  padding: 10px;
  overflow: auto;
  min-height: 0;
}
.ingestion-wizard-preview {
  flex: 1 1 auto;
  min-width: 0;
  padding: 10px;
  overflow: auto;
  min-height: 0;
  border-left: 1px solid #eef0f4;
  border-right: 1px solid #eef0f4;
  background: #fff;
}
.wizard-col-title {
  margin: 0 0 8px;
  font-weight: 600;
  color: #2a303c;
  display: flex;
  align-items: center;
  justify-content: space-between;
}
.field-count { font-weight: 400; color: #8c94a3; font-size: 12px; }

.sheet-row {
  padding: 6px 8px;
  border-radius: 6px;
  cursor: pointer;
  margin-bottom: 4px;
  display: flex;
  flex-direction: column;
  gap: 3px;
}
.sheet-row:hover { background: #eef1f6; }
.sheet-row.active { background: #e6f4ff; }
.sheet-row-main {
  display: flex;
  align-items: flex-start;
  gap: 6px;
  min-width: 0;
}
.sheet-row-name {
  flex: 1;
  min-width: 0;
  font-size: 12px;
  line-height: 16px;
  overflow-wrap: anywhere;
  word-break: break-word;
  display: -webkit-box;
  -webkit-line-clamp: 2;
  -webkit-box-orient: vertical;
  overflow: hidden;
}
.sheet-row-tag { flex: 0 0 auto; }
.sheet-row-meta { color: #8c94a3; font-size: 11px; }

.preview-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  margin-bottom: 10px;
  flex-wrap: wrap;
}
.preview-head > div:first-child {
  display: flex;
  align-items: center;
  gap: 8px;
}
.disposition-select { width: 110px; }
.preview-row-config { display: flex; align-items: center; gap: 12px; flex-wrap: wrap; }
.preview-row-config label {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  font-size: 12px;
  color: #5b6472;
}
.display-name-input { width: 140px; }

.preview-table-wrap { overflow-x: auto; }
.preview-table {
  border-collapse: collapse;
  font-size: 12px;
  min-width: 100%;
}
.preview-table th,
.preview-table td {
  border: 1px solid #eef0f4;
  padding: 4px 8px;
  white-space: nowrap;
  max-width: 180px;
  overflow: hidden;
  text-overflow: ellipsis;
}
.preview-table th.is-header { background: #e6f4ff; }
.preview-table .row-no { width: 32px; color: #8c94a3; text-align: center; }
.row-set-header {
  background: none;
  border: none;
  cursor: pointer;
  color: #8c94a3;
  font-size: 12px;
  width: 100%;
  height: 100%;
  padding: 0;
}
.row-set-header:hover { background: #bdd8f0; color: #2a303c; border-radius: 2px; }
.row-header-badge {
  display: inline-block;
  background: #1677ff;
  color: #fff;
  font-size: 10px;
  padding: 1px 5px;
  border-radius: 3px;
}
.preview-table tr.is-header-row { background: #f0f7ff; }
.preview-table tr.is-data-row td { background: #fafcff; }
.preview-empty { color: #8c94a3; padding: 24px; text-align: center; }

.field-list { display: flex; flex-direction: column; gap: 6px; }
.field-row {
  display: flex;
  flex-direction: column;
  gap: 3px;
  font-size: 12px;
  padding: 4px 0;
  border-bottom: 1px solid #eef0f4;
}
.field-row:last-child { border-bottom: none; }
.field-row-main {
  display: flex;
  align-items: center;
  gap: 8px;
  min-width: 0;
}
.field-row-sub {
  display: flex;
  align-items: center;
  padding-left: 30px;
}
.field-name {
  flex: 1;
  min-width: 0;
  line-height: 16px;
  overflow-wrap: anywhere;
  word-break: break-word;
  display: -webkit-box;
  -webkit-line-clamp: 2;
  -webkit-box-orient: vertical;
  overflow: hidden;
}
.field-type { width: 90px; flex: 0 0 auto; }
.field-hint { color: #8c94a3; font-size: 11px; margin-top: 10px; line-height: 1.5; }
.fields-empty { color: #8c94a3; padding: 16px; text-align: center; }
</style>

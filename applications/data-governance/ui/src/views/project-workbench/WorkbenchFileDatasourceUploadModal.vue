<template>
  <a-modal
    :open="open"
    :title="$t('上传数据文件 / 文档')"
    :ok-text="$t('开始上传')"
    :cancel-text="$t('取消')"
    width="920px"
    :confirm-loading="uploading"
    :ok-button-props="{ disabled: !hasUploadItems }"
    wrap-class-name="workbench-file-datasource-upload-modal"
    @update:open="$emit('update:open', $event)"
    @ok="submit"
    @cancel="clearFiles"
  >
    <div class="file-upload-modal-body">
      <div
        v-if="uploading && uploadProgress"
        class="upload-progress-block"
        data-testid="upload-progress"
      >
        <!-- 总体进度（2026-10-14）：一次选很多文件时先看整体——已完成/总数、失败数、
             按字节的总体百分比；当前文件那行单独显示，避免把"第 3/40 个"误当成整体进度。 -->
        <div class="upload-progress-overall">
          <span class="upload-progress-title">{{ progressOverallHeadline }}</span>
          <span class="upload-progress-meta">{{ progressPercent }}% · {{ progressBytesLabel }}</span>
        </div>
        <a-progress
          :percent="progressPercent"
          :show-info="false"
          size="small"
          :status="progressBarStatus"
        />
        <div class="upload-progress-head">
          <span class="upload-progress-subtitle">{{ progressHeadline }}</span>
          <span class="upload-progress-meta">{{ progressCurrentMeta }}</span>
        </div>
        <ul v-if="failedUploadItems.length" class="upload-progress-failures">
          <li v-for="item in failedUploadItems" :key="item.uid || item.name">
            {{ item.name }}：{{ item.error }}
          </li>
        </ul>
      </div>
      <a-tabs v-model:active-key="mode" class="ingest-mode-tabs">
        <a-tab-pane key="deterministic" :tab="$t('模板导入')">
          <!-- 左右分栏：左栏＝「上传模板 Excel」+「表头结构（必填）」（一整套必做操作），
               右栏＝「下载模板 · 格式规则」（参考资料），两栏彻底分开、各自成列。
               右栏内容比左栏短，靠拉伸对齐两栏高度。 -->
          <div class="template-ingest-split">
            <div class="template-ingest-main">
              <section class="template-upload-column">
                <div class="template-block-head">
                  <strong>{{ $t('上传模板 Excel') }}</strong>
                  <span>{{ $t('按固定规则解析入库，无需 AI 参与') }}</span>
                </div>
                <a-upload-dragger
                  multiple
                  accept=".xlsx,.xls"
                  :file-list="[]"
                  :before-upload="beforeUploadTemplateFiles"
                >
                  <p class="upload-title">{{ $t('拖拽 Excel 到这里，或点击选择文件') }}</p>
                  <p class="upload-hint">{{ $t('仅支持 .xlsx / .xls；每个 Sheet 对应一张表，Sheet 名建议用英文技术名（如 customer）') }}</p>
                </a-upload-dragger>

                <div
                  v-if="templateUploadItems.length"
                  class="upload-queue"
                >
                  <div class="queue-head">
                    <strong>{{ $t('待处理模板文件') }}</strong>
                    <button
                      type="button"
                      @click="clearTemplateFiles"
                    > {{ $t('清空') }} </button>
                  </div>
                  <div class="queue-list">
                    <div
                      v-for="item in templateUploadItems"
                      :key="item.uid"
                      class="queue-item"
                    >
                      <FileExcelOutlined class="queue-icon" />
                      <div class="queue-main">
                        <strong>{{ item.name }}</strong>
                        <span>{{ formatFileSize(item.size) }}</span>
                        <span
                          v-if="itemUploadStateLabel(item)"
                          class="queue-state"
                          :class="`queue-state--${itemUploadState(item)}`"
                        >{{ itemUploadStateLabel(item) }}</span>
                      </div>
                      <span class="queue-kind queue-kind--template">{{ $t('模板解析') }}</span>
                      <button
                        type="button"
                        :aria-label="$t('移除文件')"
                        @click="removeTemplateFile(item.uid)"
                      >
                        <CloseOutlined />
                      </button>
                    </div>
                  </div>
                </div>
              </section>

              <!-- 表头结构声明：逐行说清「这一行是什么」+「数据从第几行开始」。
                   不用「单行/两行/三行」三选一：真实文件常有标题行、空行、中文名在前
                   英文名在后等结构，预置类型表达不了，用户只能先去改文件。 -->
              <div class="template-layout-picker">
                <div class="template-layout-head">
                  <strong>{{ $t('表头结构') }}<span class="template-layout-required">{{ $t('（必填）') }}</span></strong>
                  <span>{{ $t('逐行说明每一行是什么、数据从第几行开始。系统按你的声明解析，不再猜测表头位置。') }}</span>
                </div>

                <div
                  v-if="templateLayoutSuggestion"
                  class="template-layout-suggestion"
                >
                  <div class="template-layout-suggestion-main">
                    <span class="template-layout-badge">{{ $t('系统推荐') }}</span>
                    <span class="template-layout-suggestion-text">{{ templateLayoutSuggestion.suggested_label }}</span>
                    <span class="template-layout-suggestion-reason">{{ templateLayoutSuggestion.reason }}</span>
                  </div>
                  <a-button
                    size="small"
                    @click="applyTemplateLayoutSuggestion"
                  >{{ $t('采用推荐') }}</a-button>
                </div>
                <p
                  v-else-if="templateLayoutLoading"
                  class="template-layout-hint"
                >{{ $t('正在按文件内容识别表头结构…') }}</p>

                <table class="template-layout-rows">
                  <thead>
                    <tr>
                      <th>{{ $t('行') }}</th>
                      <th>{{ $t('该行内容（前几列）') }}</th>
                      <th>{{ $t('这一行是什么') }}</th>
                    </tr>
                  </thead>
                  <tbody>
                    <tr
                      v-for="row in templateLayoutRows"
                      :key="row.row"
                    >
                      <td class="template-layout-row-no">{{ row.row }}</td>
                      <td class="template-layout-row-preview">{{ templateRowPreview(row.row) }}</td>
                      <td>
                        <a-select
                          v-model:value="row.role"
                          size="small"
                          style="width: 116px"
                          :options="TEMPLATE_ROW_ROLE_OPTIONS"
                          @change="markTemplateLayoutTouched"
                        />
                      </td>
                    </tr>
                  </tbody>
                </table>

                <div class="template-layout-datastart">
                  <span>{{ $t('数据从第') }}</span>
                  <a-input-number
                    v-model:value="templateDataStartRow"
                    size="small"
                    :min="2"
                    :max="20"
                    style="width: 72px"
                    @change="markTemplateLayoutTouched"
                  />
                  <span>{{ $t('行开始') }}</span>
                  <span class="template-layout-quick"> {{ $t('快捷：') }} <a
                      v-for="preset in TEMPLATE_LAYOUT_PRESETS"
                      :key="preset.key"
                      href="javascript:void(0)"
                      @click="applyTemplateLayoutPreset(preset.key)"
                    >{{ preset.label }}</a>
                  </span>
                </div>

                <!-- 主键列声明（可选，默认第一列）：模板导入不猜主键，声明哪一列是主键，
                     接入时就按这一列写表主键，1:1 直映会自动带出对象身份规则。 -->
                <div class="template-layout-pk">
                  <span>{{ $t('主键在第') }}</span>
                  <a-select
                    v-model:value="templatePrimaryKeyColumn"
                    size="small"
                    style="width: 220px"
                    :options="templatePrimaryKeyOptions"
                    @change="markTemplateLayoutTouched"
                  />
                </div>
                <p class="template-layout-pk-hint"> {{ $t('约定「主键放第一列」，可改或选不指定；选了之后接入即写入表主键。声明不是校验：重复/空值仍会在数据质量里提示。') }} </p>
                <p
                  v-if="!templateLayoutDeclaration"
                  class="template-layout-hint"
                > {{ $t('请指定「字段名行」（必填），并确保数据起始行在表头之后：表头行声明错了会把数据行当成表头。') }} </p>
              </div>
            </div>

            <section class="template-reference-column">
              <div class="template-block-head">
                <strong>{{ $t('下载模板 · 格式规则') }}</strong>
                <span>{{ $t('先下载模板照着填，或对照下面的规则自检') }}</span>
              </div>
              <div class="template-download-row">
                <a-button
                  size="small"
                  @click="downloadTemplate('simple')"
                >{{ $t('单行表头') }}</a-button>
                <a-button
                  size="small"
                  @click="downloadTemplate('two_row_header')"
                >{{ $t('两行表头') }}</a-button>
                <a-button
                  size="small"
                  type="primary"
                  ghost
                  @click="downloadTemplate('standard')"
                >{{ $t('三行表头') }}</a-button>
              </div>
              <div class="template-rules">
                <div class="template-rule-item">
                  <strong>{{ $t('单行表头') }}</strong>
                  <span>{{ $t('第 1 行字段名 · 第 2 行起数据 · 类型按值域推断') }}</span>
                </div>
                <div class="template-rule-item">
                  <strong>{{ $t('两行表头') }}</strong>
                  <span>{{ $t('第 1 行字段名 · 第 2 行中文注释 · 第 3 行起数据 · 类型按值域推断') }}</span>
                </div>
                <div class="template-rule-item">
                  <strong>{{ $t('三行表头') }}</strong>
                  <span>{{ $t('第 1 行字段名 · 第 2 行字段类型 · 第 3 行中文注释 · 第 4 行起数据') }}</span>
                </div>
                <div class="template-rule-item">
                  <strong>{{ $t('字段名') }}</strong>
                  <span>{{ $t('建议用英文（如 customer_name）；填中文会保留为显示名，系统另生成英文字段名') }}</span>
                </div>
                <div class="template-rule-item">
                  <strong>{{ $t('表中文名') }}</strong>
                  <span>{{ $t('可选：在「_tables」Sheet 按「表名 / 中文名」填（表名＝数据 Sheet 的英文名）；填了接入后就是本体对象的中文名，不填不影响导入') }}</span>
                </div>
                <div class="template-rule-item">
                  <strong>{{ $t('主键') }}</strong>
                  <span>{{ $t('约定放第一列，可在左栏改或选「不指定」；声明后接入即写入表主键') }}</span>
                </div>
                <div class="template-rule-item">
                  <strong>{{ $t('表关系') }}</strong>
                  <span>{{ $t('可选：在「_relationships」Sheet 按表内备注填；不填或删除不影响导入') }}</span>
                </div>
              </div>
            </section>
          </div>

          <div class="auto-quality-option">
            <a-checkbox v-model:checked="templateAutoQualityAssess"> {{ $t('接入完成后自动进行数据质量评估') }} </a-checkbox>
            <span class="auto-quality-hint"> {{ $t('模板模式默认不做质量评估，入库更快；需要评估时可勾选。') }} </span>
          </div>
        </a-tab-pane>

        <a-tab-pane key="ai" :tab="$t('AI 接入')">
          <div class="capability-guide">
            <div class="capability-guide-head">
              <strong>{{ $t('接入能力说明') }}</strong>
              <span>{{ $t('上传文件后，AI 助手读取并识别每个 Sheet 的表结构、表头与主键，必要时在对话中与你确认') }}</span>
            </div>
            <div class="capability-grid">
              <div class="capability-item">
                <FileExcelOutlined class="capability-icon capability-icon--file" />
                <div class="capability-body">
                  <strong>{{ $t('表格文件') }}</strong>
                  <span>{{ $t('Excel、CSV、JSON、Parquet 等，上传后由 AI 助手识别表结构、表头与主键并入库。') }}</span>
                </div>
              </div>
              <div class="capability-item">
                <FileTextOutlined class="capability-icon capability-icon--doc" />
                <div class="capability-body">
                  <strong>{{ $t('非结构化文档') }}</strong>
                  <span>{{ $t('PDF、Word、PPT、Markdown、TXT 等，上传后登记到「知识资产 → 文档资料」；要不要提取知识、要不要抽成数据表，由你在下方选择。') }}</span>
                </div>
              </div>
              <div class="capability-item capability-item--action">
                <DatabaseOutlined class="capability-icon capability-icon--db" />
                <div class="capability-body">
                  <strong>{{ $t('关系型数据库') }}</strong>
                  <span>{{ $t('MySQL、PostgreSQL、Oracle、SQL Server、达梦等，填写连接信息接入。') }}</span>
                </div>
                <a-button
                  size="small"
                  @click="openDatasource('mysql')"
                >{{ $t('去新增') }}</a-button>
              </div>
              <div class="capability-item capability-item--action">
                <ApiOutlined class="capability-icon capability-icon--api" />
                <div class="capability-body">
                  <strong>{{ $t('API 接口') }}</strong>
                  <span>{{ $t('配置接口提供方，受控探测并接入接口返回的结构化资源。') }}</span>
                </div>
                <a-button
                  size="small"
                  @click="openDatasource('http_api')"
                >{{ $t('去新增') }}</a-button>
              </div>
            </div>
          </div>

          <a-upload-dragger
            multiple
            accept=".xlsx,.xls,.csv,.tsv,.json,.jsonl,.parquet,.sql,.doc,.docx,.pdf,.txt,.md,.ppt,.pptx,.zip"
            :file-list="[]"
            :before-upload="beforeUploadFiles"
          >
            <p class="upload-title">{{ $t('拖拽文件到这里，或点击选择文件') }}</p>
            <p class="upload-hint">{{ $t('支持一次上传 Excel、CSV、JSON、Parquet、SQL、PDF、Word、PPT、Markdown、TXT、ZIP 等多种文件。') }}</p>
          </a-upload-dragger>

          <div
            v-if="uploadItems.length"
            class="upload-queue"
          >
            <div class="queue-head">
              <strong>{{ $t('待处理文件') }}</strong>
              <button
                type="button"
                @click="clearFiles"
              > {{ $t('清空') }} </button>
            </div>
            <div class="queue-list">
              <div
                v-for="item in uploadItems"
                :key="item.uid"
                class="queue-item"
              >
                <FileTextOutlined class="queue-icon" />
                <div class="queue-main">
                  <strong>{{ item.name }}</strong>
                  <span>{{ formatFileSize(item.size) }}</span>
                  <span
                    v-if="itemUploadStateLabel(item)"
                    class="queue-state"
                    :class="`queue-state--${itemUploadState(item)}`"
                  >{{ itemUploadStateLabel(item) }}</span>
                </div>
                <span
                  class="queue-kind"
                  :class="`queue-kind--${item.kind}`"
                >
                  {{ item.kindLabel }}
                </span>
                <button
                  type="button"
                  :aria-label="$t('移除文件')"
                  @click="removeFile(item.uid)"
                >
                  <CloseOutlined />
                </button>
              </div>
            </div>
          </div>

          <div
            v-if="hasDocumentItems"
            class="document-destination"
          >
            <span class="document-destination-label">{{ $t('文档去向') }}</span>
            <a-segmented
              v-model:value="documentMode"
              :options="[
                { label: $t('只归档'), value: 'archive' },
                { label: $t('提取知识'), value: 'knowledge' },
                { label: $t('抽取成数据来源'), value: 'datasource' },
              ]"
            />
            <span class="document-destination-hint">
              {{ documentMode === 'datasource'
                ? $t('文档交给 AI 抽成结构化的表（会新建一个合成数据来源），之后可用于建模与数据同步。')
                : documentMode === 'knowledge'
                  ? $t('文档交给 AI 提取其中的对象、关系、规则等内容，沉淀为可复用的知识资产。')
                  : $t('只登记到「知识资产 → 文档资料」：本轮不做提取、也不建数据来源，之后随时可以让 AI 处理。') }}
            </span>
          </div>

          <a-alert
            type="info"
            show-icon
            :message="documentMode === 'datasource'
              ? $t('表格文件上传后自动识别结构；文档则交给 AI 解析成结构化的表。')
              : documentMode === 'knowledge'
                ? $t('表格文件上传后自动识别结构；文档则交给 AI 提取知识用于后续建模。')
                : $t('表格文件上传后自动识别结构；文档只做归档留档，不启动提取或建数据来源。')"
          />

          <div class="auto-quality-option">
            <a-checkbox v-model:checked="autoQualityAssess"> {{ $t('接入完成后自动进行数据质量评估') }} </a-checkbox>
            <span class="auto-quality-hint"> {{ $t('上传完成后自动评估，本次上传的所有表格文件都会生效。') }} </span>
          </div>
        </a-tab-pane>
      </a-tabs>
    </div>
  </a-modal>
</template>

<script setup>
import { computed, ref, watch } from 'vue'
import { message } from 'ant-design-vue'
import api from '@/api'
import { formatProjectResourceSize } from '@/utils/projectResources.js'
import {
  ApiOutlined,
  CloseOutlined,
  DatabaseOutlined,
  FileExcelOutlined,
  FileTextOutlined,
} from '@ant-design/icons-vue'
import { t } from '@/i18n'
import { summarizeUploadQueue } from './uploadQueueProgress.js'

const props = defineProps({
  open: { type: Boolean, default: false },
  uploading: { type: Boolean, default: false },
  // 上传进度（分段上传按分片回传）：{ uid, fileName, index, total, loaded, totalBytes, percent, status }
  uploadProgress: { type: Object, default: null },
  projectId: { type: [Number, String], default: null },
  initialFiles: { type: Array, default: () => [] },
  checkingTemplates: { type: Boolean, default: false },
  templateCheckResults: { type: Array, default: () => [] },
})

const emit = defineEmits(['update:open', 'upload', 'upload-template', 'check-template',
  'import-template', 'open-datasource'])

const mode = ref('deterministic')
const queuedFiles = ref([])
const templateFiles = ref([])
const documentMode = ref('archive')
const autoQualityAssess = ref(true)
const templateAutoQualityAssess = ref(false)

// ── 表头结构声明（逐行角色 + 数据起始行）──────────────────────────────────
// 用户说的是「第 N 行是什么」，我们按声明解析：不再猜表头位置（项目 109 的表头被
// 猜成第 9 行就是这个猜测造成的）。系统仍会给一版推荐值，但必须由用户核对确认。
const TEMPLATE_ROW_ROLE_OPTIONS = [
  { value: 'field_name', label: t('字段名') },
  { value: 'display_name', label: t('中文名') },
  { value: 'type', label: t('字段类型') },
  { value: 'ignore', label: t('忽略') },
]
const TEMPLATE_LAYOUT_PRESETS = [
  { key: 'simple', label: t('单行表头') },
  { key: 'two_row_header', label: t('两行表头') },
  { key: 'standard', label: t('三行表头') },
]
const TEMPLATE_LAYOUT_CANDIDATE_ROWS = 4
const templateLayoutRows = ref(
  Array.from({ length: TEMPLATE_LAYOUT_CANDIDATE_ROWS }, (unused, index) => ({
    row: index + 1,
    role: 'ignore',
  })),
)
const templateDataStartRow = ref(2)
const templateLayoutSuggestion = ref(null)
const templateLayoutPreview = ref(null)
const templateLayoutLoading = ref(false)
// 当前展示的推荐/预览属于哪个文件（fileKey）：推荐必须跟着队列走，
// 否则删掉文件后会把它之前推荐的表头结构一直留在界面上（用户报告的 BUG）。
const templateLayoutSourceKey = ref('')
// 在途请求令牌：慢响应不得覆盖新文件的推荐
let templateLayoutRequestToken = 0

// ── 主键列声明（可选，默认第一列）────────────────────────────────────────────
// 模板导入**不推断**主键（见 services/template_excel._build_deterministic_layout_decisions）：
// 由用户在这里声明「第几列是主键」，接入时按声明写 TableSchema.primary_key + 列
// primary_key 标记，1:1 直映提案再据此生成对象身份规则。默认第一列是**约定**
// （模板示例第一列就是 id），不是系统猜的结论：可改、可选「不指定」。
const TEMPLATE_PRIMARY_KEY_FALLBACK_COLUMNS = 8
const templatePrimaryKeyColumn = ref(1)

const templatePrimaryKeyOptions = computed(() => {
  const rows = templateLayoutPreview.value?.rows || []
  const declaredHeaderRow = templateLayoutRows.value.find(item => item.role === 'field_name')?.row
  const headerRow = Number(declaredHeaderRow || templateLayoutSuggestion.value?.suggested?.header_row || 0)
  const headerCells = headerRow ? (rows[headerRow - 1] || []) : []
  const columnCount = headerCells.length || TEMPLATE_PRIMARY_KEY_FALLBACK_COLUMNS
  const options = [{ value: null, label: t('不指定主键（接入后再指定）') }]
  for (let index = 0; index < columnCount; index += 1) {
    const name = String(headerCells[index] || '').trim()
    options.push({
      value: index + 1,
      label: name ? t('第 {0} 列：{1}', [index + 1, name]) : t('第 {0} 列', [index + 1]),
    })
  }
  return options
})

// 声明是否可提交：必须有唯一「字段名行」，且数据起始行在表头行之后
const templateLayoutDeclaration = computed(() => {
  const rows = templateLayoutRows.value || []
  const pickRow = role => rows.find(item => item.role === role)?.row || null
  const headerRow = pickRow('field_name')
  if (!headerRow) return null
  const displayRow = pickRow('display_name')
  const typeRow = pickRow('type')
  const dataStartRow = Number(templateDataStartRow.value) || 0
  if (dataStartRow <= headerRow) return null
  if ([displayRow, typeRow].some(row => row && row >= dataStartRow)) return null
  if (new Set([headerRow, displayRow, typeRow].filter(Boolean)).size
    !== [headerRow, displayRow, typeRow].filter(Boolean).length) return null
  return {
    header_row: headerRow,
    display_row: displayRow,
    type_row: typeRow,
    data_start_row: dataStartRow,
    // 主键列（1-based，可为 null=不指定）：声明式定主键，不推断
    primary_key_column: Number(templatePrimaryKeyColumn.value) || null,
  }
})

function markTemplateLayoutTouched() {
  if (templateLayoutSuggestion.value?.suggested_label) templateLayoutSuggestion.value.touched = true
}

function templateRowPreview(rowNumber) {
  const rows = templateLayoutPreview.value?.rows || []
  const cells = (rows[rowNumber - 1] || []).filter(Boolean).slice(0, 5)
  return cells.length ? cells.join(' | ') : t('（空行）')
}

function resetTemplateLayoutRowRoles() {
  templateLayoutRows.value = Array.from({ length: TEMPLATE_LAYOUT_CANDIDATE_ROWS }, (unused, index) => ({
    row: index + 1,
    role: 'ignore',
  }))
}

// 把整块「表头结构声明」恢复到未声明状态。调用时机：队列清空/关闭弹框、或展示的
// 推荐所属文件已被移除。keepPrimaryKeyColumn=true 用于「换文件但队列还没空」：
// 主键列是用户的显式声明（可能是「不指定」），不能因为换了个文件就被悄悄改回第一列。
function resetTemplateLayoutState({ keepPrimaryKeyColumn = false } = {}) {
  templateLayoutSuggestion.value = null
  templateLayoutPreview.value = null
  templateLayoutSourceKey.value = ''
  templateLayoutLoading.value = false
  resetTemplateLayoutRowRoles()
  templateDataStartRow.value = 2
  if (!keepPrimaryKeyColumn) templatePrimaryKeyColumn.value = 1
}

// 声明的列号必须落在当前文件的列范围内：换了文件后旧列号可能不存在，
// 放着不管会在提交时被后端判 primary_key_column_missing，且下拉显示裸数字。
function normalizeTemplatePrimaryKeyColumn() {
  const current = templatePrimaryKeyColumn.value
  if (current === null || current === undefined || current === '') return
  const matched = templatePrimaryKeyOptions.value.some(option => Number(option.value) === Number(current))
  if (!matched) templatePrimaryKeyColumn.value = 1
}

function applyTemplateLayoutDeclaration(declaration = {}) {
  resetTemplateLayoutRowRoles()
  const assign = (rowNumber, role) => {
    if (!rowNumber) return
    const target = templateLayoutRows.value.find(item => item.row === Number(rowNumber))
    if (target) target.role = role
  }
  assign(declaration.header_row, 'field_name')
  assign(declaration.display_row, 'display_name')
  assign(declaration.type_row, 'type')
  templateDataStartRow.value = Number(declaration.data_start_row) || 2
}

function applyTemplateLayoutSuggestion() {
  const suggested = templateLayoutSuggestion.value?.suggested
  if (!suggested) return
  applyTemplateLayoutDeclaration(suggested)
  markTemplateLayoutTouched()
}

function applyTemplateLayoutPreset(key) {
  const presets = {
    simple: { header_row: 1, display_row: null, type_row: null, data_start_row: 2 },
    two_row_header: { header_row: 1, display_row: 2, type_row: null, data_start_row: 3 },
    standard: { header_row: 1, display_row: 3, type_row: 2, data_start_row: 4 },
  }
  const declaration = presets[key]
  if (!declaration) return
  applyTemplateLayoutDeclaration(declaration)
  markTemplateLayoutTouched()
}

// 排队文件后立刻取一版推荐（只读文件内容，不落盘、不建数据来源）
async function loadTemplateLayoutSuggestion(file) {
  if (!file || !api?.fileOnboarding?.templateLayoutSuggestion) return
  const projectIdValue = Number(props.projectId || 0) || null
  if (!projectIdValue) return
  const key = fileKey(file)
  const token = ++templateLayoutRequestToken
  templateLayoutLoading.value = true
  templateLayoutSuggestion.value = null
  templateLayoutPreview.value = null
  templateLayoutSourceKey.value = ''
  try {
    const response = await api.fileOnboarding.templateLayoutSuggestion(file, projectIdValue)
    // 丢弃过期响应：已有更新的请求，或该文件已被移出队列
    if (token !== templateLayoutRequestToken) return
    if (!templateFiles.value.some(item => fileKey(item) === key)) return
    const data = response?.data || response || {}
    if (data?.suggested) {
      templateLayoutSuggestion.value = data
      templateLayoutPreview.value = data.preview || null
      templateLayoutSourceKey.value = key
      applyTemplateLayoutDeclaration(data.suggested)
      normalizeTemplatePrimaryKeyColumn()
    }
  } catch (error) {
    if (token !== templateLayoutRequestToken) return
    // 推荐失败不阻断：用户自己逐行声明即可
    console.warn('Failed to load template layout suggestion:', error)
    message.warning(error?.response?.data?.detail || t('未能自动识别表头结构，请手动声明每行的角色'))
  } finally {
    if (token === templateLayoutRequestToken) templateLayoutLoading.value = false
  }
}

// 推荐与预览跟随文件队列：展示的推荐所属文件被移除后，要么按新的第一个文件重取，
// 要么整块清空（队列已空）。多文件共用同一份表头结构声明，所以只认第一个文件。
function refreshTemplateLayoutForQueue() {
  const files = templateFiles.value
  if (!files.length) {
    resetTemplateLayoutState()
    return
  }
  const shownKey = templateLayoutSourceKey.value
  if (shownKey && files.some(item => fileKey(item) === shownKey)) return
  resetTemplateLayoutState({ keepPrimaryKeyColumn: true })
  void loadTemplateLayoutSuggestion(files[0])
}


const uploadItems = computed(() => queuedFiles.value.map(file => ({
  uid: file.uid || `${file.name}-${file.size}-${file.lastModified}`,
  file,
  name: file.name,
  size: file.size,
  kind: detectFileUploadKind(file),
  kindLabel: detectFileUploadKind(file) === 'structured' ? t('结构化数据') : t('文档建模'),
})))

const templateUploadItems = computed(() => templateFiles.value.map(file => ({
  uid: templateFileUid(file),
  file,
  name: file.name,
  size: file.size,
  kind: 'structured',
  kindLabel: t('模板解析'),
})))

const hasDocumentItems = computed(() => uploadItems.value.some(item => item.kind === 'document'))
// 弹框底部「开始上传」按钮对两个 TAB 都生效：AI 接入看文件队列，模板导入看模板队列
const hasUploadItems = computed(() => (
  mode.value === 'ai' ? uploadItems.value.length > 0 : templateFiles.value.length > 0
))

// ── 上传进度展示 ─────────────────────────────────────────────────────────
// 进度事实源在父级（actions 层）：分片上传按分片回传，直传按 HTTP 上传事件回传；
// 队列级上下文（items/completedUids/failed）也由父级发布，这里只做展示与汇总。
const uploadSummary = computed(() => summarizeUploadQueue({
  items: props.uploadProgress?.items || [],
  currentUid: props.uploadProgress?.uid || '',
  currentLoaded: props.uploadProgress?.loaded || 0,
  currentPercent: props.uploadProgress?.percent || 0,
  completedUids: props.uploadProgress?.completedUids || [],
  failed: props.uploadProgress?.failed || [],
}))
// 总体进度优先用队列口径（多文件）；只有单文件、父级没给 items 时退化成当前文件百分比
const progressPercent = computed(() => {
  if (uploadSummary.value.totalCount > 0) return uploadSummary.value.overallPercent
  const percent = Number(props.uploadProgress?.percent)
  if (!Number.isFinite(percent)) return 0
  return Math.max(0, Math.min(100, Math.round(percent)))
})
const progressBarStatus = computed(() => {
  if (uploadSummary.value.hasFailures) return 'exception'
  return props.uploadProgress?.status === 'failed' ? 'exception' : 'active'
})
const progressOverallHeadline = computed(() => {
  const summary = uploadSummary.value
  if (!summary.totalCount) return t('正在上传：{0}', [props.uploadProgress?.fileName || t('文件')])
  const parts = [t('已完成 {0}/{1} 个文件', [summary.completedCount, summary.totalCount])]
  if (summary.failedCount) parts.push(t('失败 {0}', [summary.failedCount]))
  if (summary.queuedCount) parts.push(t('待上传 {0}', [summary.queuedCount]))
  return parts.join(' · ')
})
const progressHeadline = computed(() => {
  const info = props.uploadProgress
  if (!info) return ''
  const summary = uploadSummary.value
  const position = Number(info.total) > 1 ? t('（第 {0}/{1} 个）', [summary.currentIndex || info.index, info.total]) : ''
  return t('正在上传{0}：{1}', [position, summary.currentName || info.fileName || t('文件')])
})
const progressCurrentMeta = computed(() => t('当前文件 {0}%', [uploadSummary.value.currentPercent]))
const progressBytesLabel = computed(() => {
  const summary = uploadSummary.value
  const loaded = Number(summary.totalCount ? summary.loadedBytes : (props.uploadProgress?.loaded || 0))
  const totalBytes = Number(summary.totalCount ? summary.totalBytes : (props.uploadProgress?.totalBytes || 0))
  // 已传/总量按队列汇总（多文件才不会只看到当前文件的那点字节）；
  // 0 字节不能显示成「大小未知」——那会让人以为文件有问题，这里明确写 0 B。
  const loadedLabel = loaded > 0 ? formatFileSize(loaded) : `0 ${'B'}`
  return t('{0} {1} / {2}', [t('已传'), loadedLabel, formatFileSize(totalBytes)])
})
const failedUploadItems = computed(() => (
  Array.isArray(props.uploadProgress?.failed) ? props.uploadProgress.failed : []
))

function itemUploadState(item = {}) {
  if (!props.uploading) return ''
  const info = props.uploadProgress
  if (!info) return ''
  const failures = Array.isArray(info.failed) ? info.failed : []
  if (failures.some(entry => String(entry?.uid || '') === String(item.uid || ''))) return 'failed'
  if (info.uid && item.uid && String(info.uid) === String(item.uid)) return 'uploading'
  if (Array.isArray(info.completedUids) && info.completedUids.some(uid => String(uid) === String(item.uid))) {
    return 'uploaded'
  }
  return 'pending'
}

function itemUploadStateLabel(item = {}) {
  const state = itemUploadState(item)
  if (state === 'uploading') return t('上传中 {0}%', [uploadSummary.value.currentPercent])
  if (state === 'uploaded') return t('已上传')
  if (state === 'failed') {
    const failures = Array.isArray(props.uploadProgress?.failed) ? props.uploadProgress.failed : []
    const entry = failures.find(row => String(row?.uid || '') === String(item.uid || ''))
    return t('失败：{0}', [entry?.error || t('上传失败')])
  }
  if (state === 'pending') return t('排队中')
  return ''
}

watch(() => props.open, (open) => {
  if (open && props.initialFiles?.length) {
    appendFiles(props.initialFiles)
    return
  }
  if (!open && !props.uploading) {
    clearFiles()
    clearTemplateFiles()
  }
})

watch(() => props.uploading, (uploading) => {
  if (!uploading && !props.open) {
    clearFiles()
    clearTemplateFiles()
  }
})

function detectFileUploadKind(file = {}) {
  const name = String(file.name || file.file_name || '').toLowerCase()
  if (['.xlsx', '.xls', '.csv', '.tsv', '.json', '.jsonl', '.parquet', '.sql'].some(ext => name.endsWith(ext))) {
    return 'structured'
  }
  return 'document'
}

function beforeUploadFiles(file, fileList = []) {
  appendFiles(fileList?.length ? fileList : [file])
  return false
}

function beforeUploadTemplateFiles(file, fileList = []) {
  appendTemplateFiles(fileList?.length ? fileList : [file])
  return false
}

function appendFiles(files = []) {
  const existingKeys = new Set(queuedFiles.value.map(fileKey))
  const next = []
  for (const file of Array.from(files || []).filter(Boolean)) {
    const key = fileKey(file)
    if (!existingKeys.has(key)) {
      existingKeys.add(key)
      next.push(file)
    }
  }
  queuedFiles.value = [...queuedFiles.value, ...next]
}

function appendTemplateFiles(files = []) {
  const existingKeys = new Set(templateFiles.value.map(fileKey))
  const next = []
  for (const file of Array.from(files || []).filter(Boolean)) {
    const key = fileKey(file)
    if (!existingKeys.has(key)) {
      existingKeys.add(key)
      next.push(file)
    }
  }
  if (!next.length) return
  templateFiles.value = [...templateFiles.value, ...next]
  // 推荐始终跟随队列（多文件共用同一份表头结构声明，取队列第一个文件）
  refreshTemplateLayoutForQueue()
}

function fileKey(file = {}) {
  return `${file.name || file.file_name || ''}-${file.size || file.file_size || 0}-${file.lastModified || ''}`
}

function templateFileUid(file = {}) {
  return file.uid || fileKey(file)
}

function removeFile(uid) {
  queuedFiles.value = queuedFiles.value.filter(file => (file.uid || `${file.name}-${file.size}-${file.lastModified}`) !== uid)
}

function removeTemplateFile(uid) {
  templateFiles.value = templateFiles.value.filter(file => templateFileUid(file) !== uid)
  // 删掉的可能正是当前展示推荐的那个文件：立刻按新队列重取，队列空了就清空
  refreshTemplateLayoutForQueue()
}

function clearFiles() {
  if (props.uploading) return
  queuedFiles.value = []
}

function clearTemplateFiles() {
  if (props.uploading) return
  templateFiles.value = []
  // 文件清空 → 表头结构声明整块复位（含「系统推荐」与逐行角色），
  // 否则关掉弹框再打开、或删完文件后，上一个文件的推荐还挂在界面上
  resetTemplateLayoutState()
}

function submit() {
  // 模板导入：上传 + 创建数据来源 + 投递后台 job 由父级 handleUploadTemplateExcel 完成
  if (mode.value === 'deterministic') {
    if (!templateFiles.value.length) return
    // 表头结构必须由用户确认：猜错表头行的代价是整表解析错位/丢行，比多一步核对贵得多
    const declaration = templateLayoutDeclaration.value
    if (!declaration) {
      message.warning(t('请先声明表头结构：指定「字段名行」，并让数据起始行落在表头之后'))
      return
    }
    emit(
      'upload-template',
      templateFiles.value.map(file => ({ uid: templateFileUid(file), file })),
      templateAutoQualityAssess.value,
      declaration,
    )
    return
  }
  if (!uploadItems.value.length) return
  emit('upload', uploadItems.value.map(item => ({
    uid: item.uid,
    file: item.file,
    kind: item.kind,
    documentMode: item.kind === 'document' ? documentMode.value : undefined,
  })), documentMode.value, autoQualityAssess.value)
}

async function downloadTemplate(kind) {
  try {
    const blob = await api.fileOnboarding.downloadTemplate(kind)
    // 下载哪种模板就把声明预填成哪种（仍可由用户改）：用户拿到的是这份模板
    if (TEMPLATE_LAYOUT_PRESETS.some(preset => preset.key === kind)) {
      applyTemplateLayoutPreset(kind)
    }
    const url = URL.createObjectURL(blob)
    const link = document.createElement('a')
    link.href = url
    const templateFileNames = {
      standard: t('数据来源接入模板-三行表头.xlsx'),
      simple: t('数据来源接入模板-单行表头.xlsx'),
      two_row_header: t('数据来源接入模板-两行表头.xlsx'),
    }
    link.download = templateFileNames[kind] || t('数据来源接入模板-{0}.xlsx', [kind])
    document.body.appendChild(link)
    link.click()
    document.body.removeChild(link)
    URL.revokeObjectURL(url)
  } catch (error) {
    console.error('Failed to download template:', error)
    message.error(error?.response?.data?.detail || error?.message || t('模板下载失败'))
  }
}

function openDatasource(type) {
  emit('open-datasource', type)
}

// 文件大小展示统一走项目资源的口径（B/KB/MB/GB）；未知大小仍给出中文提示
function formatFileSize(size = 0) {
  return formatProjectResourceSize(size) || t('大小未知')
}
</script>

<style scoped>
.file-upload-modal-body {
  display: grid;
  gap: 14px;
  max-height: calc(100vh - 220px);
  overflow-y: auto;
  padding-right: 4px;
  scrollbar-gutter: stable;
}

/* 压缩上传拖拽区：ant-design-vue 默认 .ant-upload-drag 是 height:100%，
   在弹框网格内会异常撑高、溢出弹框边界，这里强制按内容高度渲染 */
.file-upload-modal-body :deep(.ant-upload-drag) {
  height: auto;
  min-height: 96px;
}

.file-upload-modal-body :deep(.ant-upload-drag .ant-upload) {
  padding: 14px 0;
}

.file-upload-modal-body :deep(.ant-upload-drag .ant-upload-btn) {
  height: auto;
}

/* 接入方式选择：AI 接入 / 确定性（模板）二选一，与系统其它弹框的 TAB 样式统一（下划线式 tabs） */
.ingest-mode-tabs {
  margin-top: -4px;
}

/* tabs 包裹后各区块不再是 modal-body 的直接子元素，需要在这里恢复区块间的上下间隙 */
.ingest-mode-tabs :deep(.ant-tabs-tabpane) {
  display: grid;
  gap: 14px;
}

.capability-guide {
  display: grid;
  gap: 10px;
  padding: 12px;
  border: 1px solid #e2e8f0;
  border-radius: 8px;
  background: #f8fafc;
}

.capability-guide-head {
  display: flex;
  align-items: baseline;
  gap: 8px;
}

.capability-guide-head strong {
  color: #0f172a;
  font-size: 13px;
}

.capability-guide-head span {
  color: #64748b;
  font-size: 12px;
}

.capability-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 10px;
}

.capability-item {
  display: grid;
  grid-template-columns: 22px minmax(0, 1fr);
  gap: 8px;
  padding: 10px;
  border: 1px solid #eef2f7;
  border-radius: 8px;
  background: #ffffff;
}

.capability-item--action {
  grid-template-columns: 22px minmax(0, 1fr) auto;
  align-items: center;
}

.capability-icon {
  font-size: 18px;
  line-height: 22px;
}

.capability-icon--file {
  color: #2563eb;
}

.capability-icon--doc {
  color: #15803d;
}

.capability-icon--db {
  color: #7c3aed;
}

.capability-icon--api {
  color: #ea580c;
}

.capability-body {
  min-width: 0;
  display: grid;
  gap: 2px;
}

.capability-body strong {
  color: #0f172a;
  font-size: 13px;
}

.capability-body span {
  color: #64748b;
  font-size: 12px;
  line-height: 1.5;
}

/* ── 模板导入 TAB：真·左右分栏 ────────────────────────────────────────────────
   左栏＝「上传模板 Excel」+「表头结构（必填）」（一整套必做操作，两块各自成卡）；
   右栏＝「下载模板 · 格式规则」（参考资料）。两栏彻底分开：右栏是独立一列，
   不再和左栏的区块上下交错。右栏内容短，靠 align-items: stretch 与左栏等高。 */
.template-ingest-split {
  display: grid;
  grid-template-columns: minmax(0, 1fr) 300px;
  gap: 12px;
  align-items: stretch;
}

.template-ingest-main {
  display: grid;
  gap: 10px;
  align-content: start;
  min-width: 0;
}

.template-upload-column,
.template-reference-column {
  display: grid;
  gap: 10px;
  align-content: start;
  padding: 12px;
  border: 1px solid #e2e8f0;
  border-radius: 8px;
  background: #f8fafc;
}

.template-block-head {
  display: grid;
  gap: 2px;
}

.template-block-head strong {
  color: #0f172a;
  font-size: 13px;
}

.template-block-head span {
  color: #64748b;
  font-size: 12px;
}

.template-download-row {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}

/* 表头结构声明区：整块浅底卡片承载，不用左侧竖条装饰 */
.template-layout-picker {
  display: grid;
  gap: 8px;
  min-width: 0;
  padding: 12px 14px;
  border: 1px solid #e2e8f0;
  border-radius: 8px;
  background: #f8fafc;
}

.template-layout-head {
  display: grid;
  gap: 2px;
}

.template-layout-head strong {
  color: #0f172a;
  font-size: 13px;
}

.template-layout-required {
  color: #dc2626;
  font-weight: 600;
}

.template-layout-head span {
  color: #64748b;
  font-size: 12px;
}

.template-layout-suggestion {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  padding: 8px 10px;
  border-radius: 6px;
  background: #eef2ff;
}

.template-layout-suggestion-main {
  display: flex;
  align-items: baseline;
  flex-wrap: wrap;
  gap: 6px;
  min-width: 0;
}

.template-layout-badge {
  padding: 1px 6px;
  border-radius: 4px;
  background: #4f46e5;
  color: #ffffff;
  font-size: 11px;
}

.template-layout-suggestion-text {
  color: #1e293b;
  font-size: 12px;
  font-weight: 600;
}

.template-layout-suggestion-reason {
  color: #64748b;
  font-size: 11px;
}

.template-layout-rows {
  width: 100%;
  border-collapse: collapse;
  font-size: 12px;
}

.template-layout-rows th {
  padding: 4px 6px;
  color: #64748b;
  font-weight: 600;
  text-align: left;
}

.template-layout-rows td {
  padding: 3px 6px;
  border-top: 1px solid #e2e8f0;
  vertical-align: middle;
}

.template-layout-row-no {
  width: 32px;
  color: #0f172a;
  font-weight: 600;
}

.template-layout-row-preview {
  max-width: 0;
  overflow: hidden;
  color: #475569;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.template-layout-datastart {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 6px;
  color: #334155;
  font-size: 12px;
}

.template-layout-quick {
  margin-left: auto;
  display: inline-flex;
  gap: 8px;
  color: #64748b;
}

/* 主键列声明：与「数据从第 N 行开始」同一行风格，说明文字换行不挤控件 */
.template-layout-pk {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 6px;
  color: #334155;
  font-size: 12px;
}

/* 主键说明在窄左栏里单独占一行（跟在 select 后面会被挤成三行） */
.template-layout-pk-hint {
  margin: -4px 0 0;
  color: #94a3b8;
  font-size: 11px;
  line-height: 1.6;
}

.template-layout-hint {
  margin: 0;
  color: #b45309;
  font-size: 12px;
}

.template-rules {
  display: grid;
  gap: 4px;
}

/* 规则列表在右栏里是窄列：标签定宽、正文紧跟其后，字号收到 11px 换取每行一条 */
.template-rule-item {
  display: grid;
  grid-template-columns: 68px minmax(0, 1fr);
  gap: 6px;
  align-items: baseline;
}

.template-rule-item strong {
  color: #0f172a;
  font-size: 11px;
  white-space: nowrap;
}

.template-rule-item span {
  color: #64748b;
  font-size: 11px;
  line-height: 1.5;
}

.document-destination {
  display: grid;
  grid-template-columns: auto auto minmax(0, 1fr);
  align-items: center;
  gap: 10px;
  padding: 10px 12px;
  border: 1px solid #e2e8f0;
  border-radius: 8px;
  background: #f8fafc;
}

.document-destination-label {
  color: #334155;
  font-size: 13px;
  font-weight: 600;
}

.document-destination-hint {
  min-width: 0;
  color: #64748b;
  font-size: 12px;
  line-height: 1.5;
}

/* 文档去向切换：用主题色高亮当前选中项，默认「抽取成数据来源」以主题色实心态呈现 */
.document-destination :deep(.ant-segmented) {
  background: #eef2ff;
  border-radius: 6px;
}

.document-destination :deep(.ant-segmented-item-selected) {
  background-color: #4f46e5;
  box-shadow: 0 1px 2px rgba(79, 70, 229, 0.35);
}

.document-destination :deep(.ant-segmented-item-selected .ant-segmented-item-label) {
  color: #fff;
  font-weight: 600;
}

/* 切换动画中的滑动块保持与选中态一致的实心主题色 */
.document-destination :deep(.ant-segmented-thumb) {
  background: #4f46e5;
  box-shadow: 0 1px 2px rgba(79, 70, 229, 0.35);
}

.auto-quality-option {
  display: flex;
  align-items: flex-start;
  gap: 10px;
  padding: 10px 12px;
  border: 1px solid #e2e8f0;
  border-radius: 8px;
  background: #f8fafc;
}

.auto-quality-option :deep(.ant-checkbox-wrapper) {
  flex: 0 0 auto;
  color: #334155;
  font-size: 13px;
  font-weight: 600;
  white-space: nowrap;
}

.ai-semantic-label {
  flex: 0 0 auto;
  color: #334155;
  font-size: 13px;
  font-weight: 600;
  white-space: nowrap;
}

.auto-quality-hint {
  min-width: 0;
  color: #64748b;
  font-size: 12px;
  line-height: 1.6;
}

.upload-title {
  margin: 0 0 4px;
  color: #0f172a;
  font-size: 14px;
  font-weight: 700;
}

.upload-hint {
  margin: 0;
  color: #64748b;
  font-size: 12px;
}

.upload-queue {
  border: 1px solid #e2e8f0;
  border-radius: 8px;
  overflow: hidden;
}

.queue-head {
  min-height: 38px;
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 8px 12px;
  border-bottom: 1px solid #e2e8f0;
  background: #f8fafc;
}

.queue-head strong {
  color: #0f172a;
  font-size: 13px;
}

.queue-head button,
.queue-item button {
  border: 0;
  background: transparent;
  color: #64748b;
  cursor: pointer;
}

.queue-list {
  max-height: 280px;
  overflow: auto;
}

.queue-item {
  display: grid;
  grid-template-columns: 22px minmax(0, 1fr) auto 24px;
  align-items: center;
  gap: 10px;
  padding: 10px 12px;
  border-bottom: 1px solid #f1f5f9;
}

.queue-item:last-child {
  border-bottom: 0;
}

.queue-icon {
  color: #64748b;
}

.queue-main {
  min-width: 0;
  display: grid;
  gap: 2px;
}

.queue-main strong,
.queue-main span {
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.queue-main strong {
  color: #0f172a;
  font-size: 13px;
}

.queue-main span {
  color: #94a3b8;
  font-size: 12px;
}

/* 上传进度：分段上传按分片回传，直传按 HTTP 上传事件回传，这里只负责展示 */
.upload-progress-block {
  display: grid;
  gap: 6px;
  margin-bottom: 12px;
  padding: 10px 12px;
  border-radius: 6px;
  background: #f8fafc;
}

.upload-progress-head {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 12px;
  min-width: 0;
}

.upload-progress-title {
  min-width: 0;
  overflow: hidden;
  color: #1f2937;
  font-size: 13px;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.upload-progress-meta {
  flex: none;
  color: #64748b;
  font-size: 12px;
}

.upload-progress-overall {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 12px;
  min-width: 0;
}

.upload-progress-subtitle {
  min-width: 0;
  overflow: hidden;
  color: #475569;
  font-size: 12px;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.upload-progress-failures {
  margin: 2px 0 0;
  padding-left: 16px;
  color: #b91c1c;
  font-size: 12px;
  line-height: 18px;
}

.queue-state {
  font-size: 12px;
}

/* 状态类名必须与 itemUploadState 的返回值一致（uploading/uploaded/pending/failed）；
   历史上的 --active/--done 从来没被用上，已删除。 */
.queue-state--uploading {
  color: #2563eb !important;
}

.queue-state--uploaded {
  color: #16a34a !important;
}

.queue-state--pending {
  color: #94a3b8 !important;
}

.queue-state--failed {
  color: #dc2626 !important;
}

.queue-kind {
  height: 22px;
  padding: 0 8px;
  border-radius: 999px;
  font-size: 12px;
  line-height: 22px;
  white-space: nowrap;
}

.queue-kind--structured {
  background: #eef2ff;
  color: #4f46e5;
}

.queue-kind--document {
  background: #f0fdf4;
  color: #15803d;
}

.queue-kind--template {
  background: #fff7ed;
  color: #ea580c;
}
</style>

<style>
.workbench-file-datasource-upload-modal .ant-modal-content {
  border-radius: 10px;
}
</style>

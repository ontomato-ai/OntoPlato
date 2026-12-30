<script setup>
import { computed, ref, watch } from 'vue'
import { DeleteOutlined, EditOutlined, PlusOutlined, ThunderboltOutlined } from '@ant-design/icons-vue'
import WorkbenchCanvasHeader from './components/WorkbenchCanvasHeader.vue'
import { t } from '@/i18n'

/**
 * 知识侧「业务问题」列表（用户 2026-09-25 归属调整的第二半）：
 * **问题本身属于知识资产**（事实源是文档/数据来源/知识片段；后端在 `/knowledge/questions` 下），
 * 所以清单、新增、导入、提取、编辑、删除都在这里；**验证**在本体模型那边。
 *
 * 顶栏动作与数据契约都沿用原来的「问答验证」模块，避免模块退场后丢入口：
 *   question-action: extract（AI 提取）/ import（导入）/ create（手动新增）/ edit / delete。
 * 验证状态只读展示（验证结论以本体侧为准）。
 */
/**
 * 状态词表必须与后端**逐字对齐**（2026-10-24 修）：
 * 权威来源是 `backend/services/ontology_workbench_questions.py::STATUS_LABELS`——
 *   answerable=可回答 / partially_answerable=部分可回答 / not_answerable=不可回答 /
 *   ambiguous=口径不清 / not_validated=未验证。
 * 旧实现只认 `answerable|partial|unanswerable`，其余"有值但不是这三个"的状态一律落到
 * `unanswerable`：于是**未验证**、**部分可回答**、**口径不清** 在业务问题列表里全被显示成
 * 「不可回答」（用户 2026-10-24 反馈：AI 对话框里验证通过后列表仍显示不可回答）。
 * 现在两种词表都映射到同一组展示项，并且优先用后端给的 `status_label`。
 */
const STATUS_META = {
  answerable: { label: t('可回答'), tone: 'good' },
  partial: { label: t('部分可回答'), tone: 'partial' },
  unanswerable: { label: t('不可回答'), tone: 'bad' },
  ambiguous: { label: t('口径不清'), tone: 'partial' },
  unverified: { label: t('未验证'), tone: 'idle' },
}

const STATUS_ALIASES = {
  answerable: 'answerable',
  answered: 'answerable',
  answerable_with_evidence: 'answerable',
  partially_answerable: 'partial',
  partial: 'partial',
  partially: 'partial',
  not_answerable: 'unanswerable',
  unanswerable: 'unanswerable',
  not_answered: 'unanswerable',
  ambiguous: 'ambiguous',
  unclear: 'ambiguous',
  not_validated: 'unverified',
  unvalidated: 'unverified',
  pending: 'unverified',
}

const props = defineProps({
  questions: { type: Array, default: () => [] },
  selectedKey: { type: String, default: '' },
})

const emit = defineEmits([
  'select-node',
  'question-action',
])

const rows = computed(() => (Array.isArray(props.questions) ? props.questions : []))
// 分页（用户 2026-09-29）：与知识素材/问数语义同一套「极简行 + 分页」；每页 20 条。
const PAGE_SIZE = 20
const page = ref(1)
const pagedRows = computed(() => rows.value.slice((page.value - 1) * PAGE_SIZE, page.value * PAGE_SIZE))
watch(rows, () => { page.value = 1 })

function title(row = {}) {
  return String(row.question_text || row.questionText || row.text || row.title || '').trim() || t('未命名业务问题')
}

function publicId(row = {}) {
  return String(row.question_id || row.questionId || row.id || '')
}

function treeKey(row = {}) {
  const raw = publicId(row) || title(row)
  const key = String(raw || '').trim().replace(/\s+/g, '_').replace(/[^\w\u4e00-\u9fa5.-]/g, '_').slice(0, 60) || 'unknown'
  return `question-${key}`
}

function validationStatus(row = {}) {
  const raw = String(row.validation_status || row.validationStatus || '').trim().toLowerCase()
  if (!raw) return 'unverified'
  return STATUS_ALIASES[raw] || 'unverified'
}

/** 展示文案：后端给了 `status_label` 就用它，保证与本体侧/门禁同一口径。 */
function statusLabel(row = {}) {
  const backendLabel = String(row.status_label || row.statusLabel || row.validationStatusLabel || '').trim()
  if (backendLabel) return backendLabel
  return STATUS_META[validationStatus(row)].label
}

const stats = computed(() => ({
  total: rows.value.length,
  verified: rows.value.filter(row => validationStatus(row) !== 'unverified').length,
  answerable: rows.value.filter(row => validationStatus(row) === 'answerable').length,
}))

function priorityLabel(row = {}) {
  const raw = String(row.priority || '').trim().toLowerCase()
  return { core: t('核心'), high: t('高'), medium: t('中'), low: t('低') }[raw] || ''
}

function selectRow(row = {}) {
  const id = publicId(row)
  emit('select-node', {
    key: treeKey(row),
    title: title(row),
    kind: '业务问题',
    summary: row.question_set_name || row.questionSetName || '',
    nodeType: 'business-question',
    questionId: id,
    validationStatus: validationStatus(row),
    payload: row,
    defaultDrawerTab: 'detail',
    questionOntologyReferences: row.questionOntologyReferences || {},
  })
}

function isSelected(row = {}) {
  const selected = String(props.selectedKey || '').trim()
  if (!selected) return false
  const id = publicId(row)
  return selected === treeKey(row) || (Boolean(id) && (selected === id || selected.endsWith(id)))
}
</script>

<template>
  <section class="knowledge-question-list">
    <WorkbenchCanvasHeader>
      <template #meta>
        <span class="knowledge-question-stat">{{ $t('共 \u007b0\u007d 个问题', [stats.total]) }}</span>
        <span class="knowledge-question-stat">{{ $t('已验证 \u007b0\u007d', [stats.verified]) }}</span>
        <span class="knowledge-question-stat">{{ $t('可回答 \u007b0\u007d', [stats.answerable]) }}</span>
      </template>
      <template #actions>
        <button
          type="button"
          class="knowledge-question-action"
          :aria-label="$t('一键提取业务问题')"
          @click="emit('question-action', 'extract')"
        >
          <ThunderboltOutlined />
          <span>{{ $t('提取问题') }}</span>
        </button>
        <a-dropdown
          trigger="click"
          placement="bottomRight"
        >
          <button
            type="button"
            class="knowledge-question-action knowledge-question-action--primary"
            :aria-label="$t('新增业务问题')"
          >
            <PlusOutlined />
            <span>{{ $t('新增问题') }}</span>
          </button>
          <template #overlay>
            <a-menu>
              <a-menu-item
                key="import"
                @click="emit('question-action', 'import')"
              > {{ $t('导入问题') }} </a-menu-item>
              <a-menu-item
                key="create"
                @click="emit('question-action', 'create')"
              > {{ $t('手动新增') }} </a-menu-item>
            </a-menu>
          </template>
        </a-dropdown>
      </template>
    </WorkbenchCanvasHeader>

    <div class="knowledge-question-body">
      <ul class="knowledge-question-rows">
        <li
          v-for="row in pagedRows"
          :key="treeKey(row)"
          class="knowledge-question-row"
          :class="{ 'is-selected': isSelected(row) }"
          role="button"
          tabindex="0"
          :aria-label="title(row)"
          @click="selectRow(row)"
          @keydown.enter.prevent="selectRow(row)"
          @keydown.space.prevent="selectRow(row)"
        >
          <span class="knowledge-question-row-main">
            <strong>{{ title(row) }}</strong>
            <em>
              {{ row.question_set_name || row.questionSetName || $t('未分组问题') }}
              <template v-if="priorityLabel(row)"> {{ $t('· 优先级\u007b0\u007d', [priorityLabel(row)]) }}</template>
            </em>
          </span>
          <span
            class="knowledge-question-status"
            :class="`tone-${STATUS_META[validationStatus(row)].tone}`"
            :title="$t('验证结论来自本体模型，这里只读展示')"
          >
            {{ statusLabel(row) }}
          </span>
          <span class="knowledge-question-row-actions">
            <button
              type="button"
              :aria-label="$t('编辑业务问题')"
              :title="$t('编辑')"
              @click.stop="emit('question-action', 'edit', { nodeType: 'business-question', key: treeKey(row), questionId: publicId(row), payload: row })"
            >
              <EditOutlined />
            </button>
            <button
              type="button"
              :aria-label="$t('删除业务问题')"
              :title="$t('删除')"
              @click.stop="emit('question-action', 'delete', { nodeType: 'business-question', key: treeKey(row), questionId: publicId(row), payload: row })"
            >
              <DeleteOutlined />
            </button>
          </span>
        </li>
      </ul>

      <div
        v-if="!rows.length"
        class="knowledge-question-empty"
      >
        <h3>{{ $t('还没有业务问题') }}</h3>
        <p>{{ $t('点「提取问题」让 AI 从知识资产、数据来源和当前本体里补充，或「新增问题」手动录入。') }}</p>
      </div>
    </div>
        <!-- 分页（用户 2026-09-29）：极简列表 + 分页，仅在超过一页时显示 -->
      <div
        v-if="rows.length > PAGE_SIZE"
        class="knowledge-list-pager"
      >
        <a-pagination
          size="small"
          :current="page"
          :page-size="PAGE_SIZE"
          :total="rows.length"
          :show-size-changer="false"
          :page-size-options="['10', '20', '50', '100']"
          @change="(p) => { page = p }"
        />
      </div></section>
</template>

<style scoped>
.knowledge-question-list {
  position: relative;
  min-width: 0;
  min-height: 0;
  height: 100%;
  display: flex;
  flex-direction: column;
  overflow: hidden;
  background: #fff;
}

.knowledge-question-stat { color: #94a3b8; font-size: 12px; }

.knowledge-question-action {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  height: 26px;
  padding: 0 10px;
  border: 1px solid #e8ecf3;
  border-radius: 999px;
  background: #fff;
  color: #475569;
  font-size: 12px;
  cursor: pointer;
  transition: background-color .14s ease, border-color .14s ease, color .14s ease;
}
.knowledge-question-action:hover { background: #eef2ff; border-color: #c7d2fe; color: #4338ca; }
.knowledge-question-action--primary { border-color: #c7d2fe; color: #4f46e5; }

.knowledge-question-body {
  flex: 1;
  min-height: 0;
  overflow: auto;
  padding: 8px 10px 16px;
}

.knowledge-question-rows {
  list-style: none;
  margin: 2px 0 0;
  padding: 0;
  display: grid;
  gap: 4px;
}
.knowledge-question-row {
  display: grid;
  grid-template-columns: 1fr auto auto;
  align-items: center;
  gap: 10px;
  padding: 9px 10px;
  border: 1px solid #eef2f7;
  border-radius: 10px;
  background: #fff;
  cursor: pointer;
  transition: border-color .14s ease, background-color .14s ease;
}
.knowledge-question-row:hover { border-color: #dfe6f2; background: #fafbff; }
.knowledge-question-row.is-selected { border-color: #c7d2fe; background: #f7f9ff; }
.knowledge-question-row:focus-visible { outline: 2px solid #c7d2fe; outline-offset: 1px; }

.knowledge-question-row-main { display: grid; gap: 2px; min-width: 0; }
.knowledge-question-row-main strong {
  color: #1f2937;
  font-size: 13px;
  font-weight: 600;
  line-height: 19px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.knowledge-question-row-main em {
  color: #94a3b8;
  font-size: 12px;
  font-style: normal;
  line-height: 18px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.knowledge-question-status {
  padding: 2px 8px;
  border-radius: 999px;
  font-size: 11.5px;
  white-space: nowrap;
}
.knowledge-question-status.tone-good { background: #eefbf3; color: #15803d; }
.knowledge-question-status.tone-partial { background: #fef9ec; color: #b45309; }
.knowledge-question-status.tone-bad { background: #fef2f2; color: #b91c1c; }
.knowledge-question-status.tone-idle { background: #f4f6f9; color: #64748b; }

.knowledge-question-row-actions {
  display: inline-flex;
  gap: 2px;
  opacity: 0;
  transition: opacity .14s ease;
}
.knowledge-question-row:hover .knowledge-question-row-actions,
.knowledge-question-row:focus-visible .knowledge-question-row-actions { opacity: 1; }
.knowledge-question-row-actions button {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 24px;
  height: 24px;
  border: 0;
  border-radius: 6px;
  background: transparent;
  color: #94a3b8;
  cursor: pointer;
}
.knowledge-question-row-actions button:hover { background: #eef2ff; color: #4f46e5; }

.knowledge-question-empty {
  display: grid;
  gap: 4px;
  justify-items: center;
  padding: 44px 16px;
  text-align: center;
}
.knowledge-question-empty h3 { margin: 0; color: #334155; font-size: 14px; font-weight: 600; }
.knowledge-question-empty p { margin: 0; color: #94a3b8; font-size: 12.5px; }
</style>



<style scoped>
/* 用户 2026-09-29：业务问题列表同样改**极简普通列表**（去卡片）+ 底部右对齐分页。 */
.knowledge-question-rows {
  display: block;
  margin: 0;
  padding: 0;
  border-top: 1px solid #f1f3f7;
}
.knowledge-question-row {
  display: grid;
  grid-template-columns: minmax(0, 1fr) auto auto;
  align-items: center;
  gap: 10px;
  padding: 8px 12px;
  border: 0;
  border-bottom: 1px solid #f1f3f7;
  border-radius: 0;
  background: transparent;
  box-shadow: none;
}
.knowledge-question-row:hover { background: #f8fafc; }
.knowledge-question-row.is-selected { background: #f5f7ff; }
.knowledge-list-pager {
  display: flex;
  justify-content: flex-end;
  padding: 10px 12px 4px;
}
</style>




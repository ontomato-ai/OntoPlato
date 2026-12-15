<script setup>
import { computed, ref, watch } from 'vue'
import { DeleteOutlined, EditOutlined, PlusOutlined, UploadOutlined, BookOutlined } from '@ant-design/icons-vue'
import WorkbenchCanvasHeader from './components/WorkbenchCanvasHeader.vue'
import WorkbenchSegmentedTabs from './components/WorkbenchSegmentedTabs.vue'
import { t } from '@/i18n'

/**
 * 知识素材列表（用户 2026-09-25 知识资产三分 TAB 之一）：
 * 对象 / 关系 / 术语 / 规则 四类知识素材的清单视图 —— 取代原来"左树 + 素材导图画布"两栏。
 * 导图（WorkbenchKnowledgeGraph.vue）对素材浏览没有额外信息量，组件保留不删。
 *
 * 动作契约与左树一致（`knowledge-row-action`）：
 *   create_knowledge_asset（组级新增，带 { assetType }）/ edit_knowledge_asset / delete_knowledge_asset。
 * 左树退场后这些入口必须由本列表承接，否则"新增/编辑/删除知识"会丢。
 */
const props = defineProps({
  knowledgeAssets: { type: Object, default: () => ({}) },
  focusedAssetType: { type: String, default: '' },
  focusedAssetKey: { type: String, default: '' },
})

const emit = defineEmits([
  'select-node',
  'knowledge-row-action',
  'upload-document',
  'open-industry-packs',
])

const GROUPS = [
  { key: 'objects', assetType: 'object', label: t('对象'), kind: t('对象') },
  { key: 'relations', assetType: 'relation', label: t('关系'), kind: t('关系') },
  { key: 'terms', assetType: 'term', label: t('术语'), kind: t('术语') },
  { key: 'rules', assetType: 'rule', label: t('规则'), kind: t('规则') },
]

const activeGroup = ref('objects')

function rowsOf(assetType = '') {
  const list = props.knowledgeAssets?.[`${assetType}s`]
  return Array.isArray(list) ? list : []
}

const counts = computed(() => Object.fromEntries(
  GROUPS.map(group => [group.assetType, rowsOf(group.assetType).length]),
))

const segments = computed(() => GROUPS.map(group => ({
  key: group.key,
  label: group.label,
  count: counts.value[group.assetType] || 0,
})))

const currentGroup = computed(() => GROUPS.find(group => group.key === activeGroup.value) || GROUPS[0])
const currentRows = computed(() => rowsOf(currentGroup.value.assetType))
// 分页（用户 2026-09-29）：三个列表统一为「极简行 + 分页」；每页 20 条，切换类型回到第 1 页。
const PAGE_SIZE = 20
const page = ref(1)
const pagedRows = computed(() => currentRows.value.slice((page.value - 1) * PAGE_SIZE, page.value * PAGE_SIZE))
watch(currentGroup, () => { page.value = 1 })

/** 关系行的展示名（用户 2026-09-29）：拼「主体 关系 客体」，避免整列「未命名关系」。 */
function relationDisplay(row = {}) {
  const subject = String(row.subject || row.source || row.subject_object_name || row.source_object_name || '').trim()
  const predicate = String(row.predicate || row.label || row.relation_type || '').trim()
  const object = String(row.object || row.target || row.object_object_name || row.target_object_name || '').trim()
  if (!subject && !object) return ''
  return [subject, predicate || t('关联'), object].filter(Boolean).join(' ')
}

function rowTitle(row = {}) {
  if (currentGroup.value.assetType === 'relation') {
    const composed = relationDisplay(row)
    if (composed) return composed
  }
  return String(
    row.displayName || row.display_name || row.canonicalName || row.canonical_name
    || row.term || row.name || row.rule_name || row.title || '',
  ).trim() || t('未命名{0}', [currentGroup.value.kind])
}

function rowSummary(row = {}) {
  // 用户 2026-09-29：关系行的第二行改为「关系类型 · 置信度 · 证据 · 状态」——
  // 原来这里显示的是 "关系" 二字，与 TAB 完全重复、没有信息量。
  if (currentGroup.value.assetType === 'relation') {
    const parts = []
    if (row.relation_kind_label) parts.push(row.relation_kind_label)
    const confidence = Number(row.confidence)
    if (Number.isFinite(confidence) && confidence > 0) parts.push(t('置信度 {0}', [confidence.toFixed(2)]))
    if (Number(row.evidence_count) > 0) parts.push(t('证据 {0} 条', [Number(row.evidence_count)]))
    const status = String(row.effective_status_label || row.status_label || '').trim()
    if (status) parts.push(status)
    if (parts.length) return parts.join(' · ')
  }
  return String(row.definition || row.description || row.source_summary || row.sourceSummary || '').trim()
}

function rowKey(row = {}) {
  return `${currentGroup.value.key}-${row.id || rowTitle(row)}`
}

/** 组级「新增知识」：与左树同一契约（node 解析后取 assetType）。 */
function createAsset() {
  emit('knowledge-row-action', 'create_knowledge_asset', {
    nodeType: 'knowledge-group',
    key: `knowledge-${currentGroup.value.key}`,
    title: currentGroup.value.label,
    payload: { assetType: currentGroup.value.assetType, rows: currentRows.value },
  })
}

function assetNode(row = {}) {
  return {
    nodeType: 'knowledge-asset',
    key: rowKey(row),
    title: rowTitle(row),
    kind: currentGroup.value.kind,
    knowledgeAssetType: currentGroup.value.assetType,
    assetType: currentGroup.value.assetType,
    payload: row,
    defaultDrawerTab: 'detail',
  }
}

function selectRow(row = {}) {
  emit('select-node', assetNode(row))
}

function editAsset(row = {}) {
  emit('knowledge-row-action', 'edit_knowledge_asset', assetNode(row))
}

function deleteAsset(row = {}) {
  emit('knowledge-row-action', 'delete_knowledge_asset', assetNode(row))
}
</script>

<template>
  <section class="knowledge-asset-list">
    <WorkbenchCanvasHeader wrap>
      <!-- 用户 2026-09-29：类型切换（对象/关系/术语/规则）移到这一行**左侧**，与右侧的
           上传知识 / 行业素材 / 新建对象同一行；TAB 自带数量，原先这里那行「对象 21」统计与之重复，已删除。 -->
      <template #meta>
        <WorkbenchSegmentedTabs
          v-model="activeGroup"
          :options="segments"
          :aria-label="$t('知识素材类型')"
        />
      </template>
      <template #actions>
        <button
          type="button"
          class="knowledge-asset-action"
          :aria-label="$t('上传文件提取知识')"
          @click="emit('upload-document')"
        >
          <UploadOutlined />
          <span>{{ $t('上传知识') }}</span>
        </button>
        <button
          type="button"
          class="knowledge-asset-action"
          :aria-label="$t('行业素材')"
          @click="emit('open-industry-packs')"
        >
          <BookOutlined />
          <span>{{ $t('行业素材') }}</span>
        </button>
        <button
          type="button"
          class="knowledge-asset-action knowledge-asset-action--primary"
          :aria-label="$t('新增\u007b0\u007d', [currentGroup.kind])"
          @click="createAsset"
        >
          <PlusOutlined />
          <span>{{ $t('新增\u007b0\u007d', [currentGroup.kind]) }}</span>
        </button>
      </template>
    </WorkbenchCanvasHeader>

    <div class="knowledge-asset-body">
      <ul class="knowledge-asset-rows">
        <li
          v-for="row in pagedRows"
          :key="rowKey(row)"
          class="knowledge-asset-row"
          :class="{ 'is-selected': focusedAssetType === currentGroup.assetType && focusedAssetKey === rowKey(row) }"
          role="button"
          tabindex="0"
          :aria-label="rowTitle(row)"
          @click="selectRow(row)"
          @keydown.enter.prevent="selectRow(row)"
          @keydown.space.prevent="selectRow(row)"
        >
          <span class="knowledge-asset-row-main">
            <strong>{{ rowTitle(row) }}</strong>
            <em>{{ rowSummary(row) || currentGroup.kind }}</em>
          </span>
          <span class="knowledge-asset-row-actions">
            <button
              type="button"
              :aria-label="$t('编辑知识')"
              :title="$t('编辑')"
              @click.stop="editAsset(row)"
            >
              <EditOutlined />
            </button>
            <button
              type="button"
              :aria-label="$t('删除知识')"
              :title="$t('删除')"
              @click.stop="deleteAsset(row)"
            >
              <DeleteOutlined />
            </button>
          </span>
        </li>
      </ul>

      <div
        v-if="!currentRows.length"
        class="knowledge-asset-empty"
      >
        <h3>{{ $t('还没有\u007b0\u007d', [currentGroup.label]) }}</h3>
        <p>{{ $t('上传业务文档让 AI 提取，或点右上角「新增\u007b0\u007d」手动补一条。', [currentGroup.kind]) }}</p>
      </div>
    </div>
        <!-- 分页（用户 2026-09-29）：极简列表 + 分页，仅在超过一页时显示 -->
      <div
        v-if="currentRows.length > PAGE_SIZE"
        class="knowledge-list-pager"
      >
        <a-pagination
          size="small"
          :current="page"
          :page-size="PAGE_SIZE"
          :total="currentRows.length"
          :show-size-changer="false"
          :page-size-options="['10', '20', '50', '100']"
          @change="(p) => { page = p }"
        />
      </div></section>
</template>

<style scoped>
.knowledge-asset-list {
  position: relative;
  min-width: 0;
  min-height: 0;
  height: 100%;
  display: flex;
  flex-direction: column;
  overflow: hidden;
  background: #fff;
}

.knowledge-asset-stat { color: #94a3b8; font-size: 12px; }

.knowledge-asset-action {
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
.knowledge-asset-action:hover { background: #eef2ff; border-color: #c7d2fe; color: #4338ca; }
.knowledge-asset-action--primary { border-color: #c7d2fe; color: #4f46e5; }

.knowledge-asset-body {
  flex: 1;
  min-height: 0;
  overflow: auto;
  padding: 8px 10px 16px;
}

.knowledge-asset-rows {
  list-style: none;
  margin: 10px 0 0;
  padding: 0;
  display: grid;
  gap: 4px;
}
.knowledge-asset-row {
  display: grid;
  grid-template-columns: 1fr auto;
  align-items: center;
  gap: 10px;
  padding: 9px 10px;
  border: 1px solid #eef2f7;
  border-radius: 10px;
  background: #fff;
  cursor: pointer;
  transition: border-color .14s ease, background-color .14s ease;
}
.knowledge-asset-row:hover { border-color: #dfe6f2; background: #fafbff; }
.knowledge-asset-row.is-selected { border-color: #c7d2fe; background: #f7f9ff; }
.knowledge-asset-row:focus-visible { outline: 2px solid #c7d2fe; outline-offset: 1px; }

.knowledge-asset-row-main { display: grid; gap: 2px; min-width: 0; }
.knowledge-asset-row-main strong {
  color: #1f2937;
  font-size: 13px;
  font-weight: 600;
  line-height: 19px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.knowledge-asset-row-main em {
  color: #94a3b8;
  font-size: 12px;
  font-style: normal;
  line-height: 18px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.knowledge-asset-row-actions {
  display: inline-flex;
  gap: 2px;
  opacity: 0;
  transition: opacity .14s ease;
}
.knowledge-asset-row:hover .knowledge-asset-row-actions,
.knowledge-asset-row:focus-visible .knowledge-asset-row-actions { opacity: 1; }
.knowledge-asset-row-actions button {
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
.knowledge-asset-row-actions button:hover { background: #eef2ff; color: #4f46e5; }

.knowledge-asset-empty {
  display: grid;
  gap: 4px;
  justify-items: center;
  padding: 44px 16px;
  text-align: center;
}
.knowledge-asset-empty h3 { margin: 0; color: #334155; font-size: 14px; font-weight: 600; }
.knowledge-asset-empty p { margin: 0; color: #94a3b8; font-size: 12.5px; }
</style>

<style scoped>
/* 用户 2026-09-29：上传知识 / 行业素材 / 新建对象 去掉**胶囊**，改为与「AI 提取 / 新增语义」同款按钮：
   32px 高、6px 圆角、1px 描边、13px/500；主操作（新增X）为实心靛蓝。 */
.knowledge-asset-action {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  height: 32px;
  padding: 0 13px;
  border: 1px solid #dbe3ee;
  border-radius: 6px;
  background: #fff;
  color: #1e293b;
  font-size: 13px;
  font-weight: 500;
  cursor: pointer;
  transition: background-color .14s ease, border-color .14s ease, color .14s ease;
}
.knowledge-asset-action:hover { background: #f8faff; border-color: #a5b4fc; color: #4338ca; }
.knowledge-asset-action--primary { border-color: #4f46e5; background: #4f46e5; color: #fff; }
.knowledge-asset-action--primary:hover { background: #4338ca; border-color: #4338ca; color: #fff; }
</style>



<style scoped>
/* 用户 2026-09-29：知识素材列表改**极简普通列表**（去卡片）——与问数语义同一套：
   行 + 下分割线，无边框/圆角/阴影；hover 与选中用整行浅底；底部右对齐分页。 */
.knowledge-asset-rows {
  display: block;
  margin: 0;
  padding: 0;
  border-top: 1px solid #f1f3f7;
}
.knowledge-asset-row {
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
.knowledge-asset-row:hover { background: #f8fafc; }
.knowledge-asset-row.is-selected { background: #f5f7ff; }
.knowledge-list-pager {
  display: flex;
  justify-content: flex-end;
  min-width: 0;
  padding: 10px 12px 4px;
}
.knowledge-list-pager :deep(.ant-pagination) {
  display: flex;
  justify-content: flex-end;
  flex-wrap: wrap;
  max-width: 100%;
  row-gap: 4px;
}
</style>






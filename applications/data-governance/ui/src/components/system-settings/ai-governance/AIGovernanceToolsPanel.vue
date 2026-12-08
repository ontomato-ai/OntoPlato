<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue'
import api from '@/api'
import { t as i18nT } from '@/i18n'
// 用户 2026-09-30：层筛选改用**平台统一分段控件**（统计跟在 TAB 文字后面，不再自写 .layer-tab）。
import WorkbenchSegmentedTabs from '@/views/project-workbench/components/WorkbenchSegmentedTabs.vue'

interface ToolItem {
  tool_key: string
  name?: string
  description?: string
  tool_layer?: string
  capability_domain?: string
  contains_llm_call?: boolean
  enabled_for_harness?: boolean
  langchain_compatible?: boolean
  mutates_business_state?: boolean
  operation_type?: string
  safety?: string
  requires_confirmation?: boolean
  input_schema?: Record<string, any>
  output_schema?: Record<string, any>
}

const loading = ref(false)
const tools = ref<ToolItem[]>([])
const search = ref('')
const activeLayer = ref('all')
/** 用户 2026-09-30：新增"用途（能力域）"筛选维度 —— 本体写入/读取/校验、数据库读写、搜索… */
const activeDomain = ref('all')
/* 用户 2026-09-30：详情改为**弹框**（原来行内展开），因此不再需要 expanded 状态。 */
const detailOpen = ref(false)
const detailTool = ref<ToolItem | null>(null)
// 用户 2026-09-30：**加分页** —— 原来所有工具一屏铺完（几十项），用户反映"乱、拥挤、没分页"。
const page = ref(1)
const pageSize = ref(10)

/* 用户 2026-09-30：分层文案改为**用户看得懂的说法**（原来是"依据层/草稿层/提交层/工具层"这类内部术语）。 */
const toolLayerLabel: Record<string, string> = {
  evidence: i18nT('只读查询'),
  draft: i18nT('生成草稿'),
  commit: i18nT('写入数据'),
  utility: i18nT('辅助工具'),
}

const capabilityDomainLabel: Record<string, string> = {
  business_commit: i18nT('业务提交'), db_read: i18nT('数据库读取'), db_write: i18nT('数据库写入'),
  ontology_write: i18nT('本体写入'), ontology_read: i18nT('本体读取'), ontology_validate: i18nT('本体校验'),
  ontology_report: i18nT('本体报告'), ontology_mapping: i18nT('本体映射'), ontology_audit: i18nT('本体审计'),
  ontology_snapshot: i18nT('本体快照'), ontology_quality: i18nT('本体质量'),
  validation: i18nT('校验'), search: i18nT('搜索'), interaction: i18nT('交互'),
  context: i18nT('上下文'), runtime: i18nT('运行时'), model_task: i18nT('模型任务'),
  agent_ops: i18nT('Agent 操作'), artifact: i18nT('产物管理'), ui_navigation: i18nT('界面导航'),
}

const layerOptions = [
  { key: 'all', label: i18nT('全部') },
  { key: 'evidence', label: i18nT('只读查询') },
  { key: 'draft', label: i18nT('生成草稿') },
  { key: 'commit', label: i18nT('写入数据') },
  { key: 'utility', label: i18nT('辅助工具') },
]

const filteredTools = computed(() => {
  let list = tools.value
  if (activeLayer.value !== 'all') list = list.filter((t) => (t.tool_layer || 'utility') === activeLayer.value)
  // 用户 2026-09-30：新增"用途（能力域）"筛选 —— 例如本体写入/读取/校验、数据库读写、搜索…
  if (activeDomain.value !== 'all') list = list.filter((t) => String(t.capability_domain || '') === activeDomain.value)
  const q = search.value.trim().toLowerCase()
  if (q) list = list.filter((t) => [t.tool_key, t.name, t.description, t.capability_domain].join(' ').toLowerCase().includes(q))
  return list
})

/** 用户 2026-09-30：分页后的可见列表（每页 10 条，切筛选/搜索时回到第 1 页）。 */
const pagedTools = computed(() => {
  const start = (page.value - 1) * pageSize.value
  return filteredTools.value.slice(start, start + pageSize.value)
})
watch([activeLayer, activeDomain, search], () => { page.value = 1 })

const layerCounts = computed(() => {
  const counts: Record<string, number> = { all: tools.value.length }
  for (const t of tools.value) counts[t.tool_layer || 'utility'] = (counts[t.tool_layer || 'utility'] || 0) + 1
  return counts
})

/** 层筛选 TAB：**统计跟在 TAB 文字后面**（用户 2026-09-30，列表上方不再单独放统计块）。 */
const layerTabOptions = computed(() => layerOptions
  .map((opt) => ({ key: opt.key, label: opt.label, count: layerCounts.value[opt.key] || 0 })))

/** 用途下拉：只列当前数据里真实出现的能力域，按中文名排序。 */
const domainOptions = computed(() => {
  const seen = new Map<string, string>()
  for (const t of tools.value) {
    const key = String(t.capability_domain || '')
    if (!key || seen.has(key)) continue
    seen.set(key, formatCapabilityDomain(key))
  }
  const items = Array.from(seen.entries())
    .sort((a, b) => String(a[1]).localeCompare(String(b[1]), 'zh-Hans-CN'))
    .map(([value, label]) => ({ value, label }))
  return [{ value: 'all', label: i18nT('全部用途') }, ...items]
})

/** 详情弹框（用户 2026-09-30：点工具弹框看详情）。 */
function openDetail(tool: ToolItem) {
  detailTool.value = tool
  detailOpen.value = true
}

const emit = defineEmits(['count-change'])
watch(filteredTools, (list) => { emit('count-change', list.length) }, { immediate: true })

function formatToolLayer(layer?: string) { return toolLayerLabel[layer || 'utility'] || layer || i18nT('工具层') }
function formatCapabilityDomain(domain?: string) { return capabilityDomainLabel[domain || ''] || domain || '-' }
function isWriteTool(item: ToolItem) { return !!item.mutates_business_state || item.tool_layer === 'commit' }
function hasHarnessExposure(item: ToolItem) {
  // 用户 2026-09-30：文案去技术化（原来"可暴露/含 LLM/不可暴露"用户看不懂）。
  if (item.enabled_for_harness === false) return { label: i18nT('AI 不可用'), color: 'default' }
  if (item.contains_llm_call) return { label: i18nT('AI 可用 · 含模型调用'), color: 'red' }
  if (item.langchain_compatible === false) return { label: i18nT('AI 不可用'), color: 'orange' }
  return { label: i18nT('AI 可用'), color: 'green' }
}
function schemaFieldNames(schema: Record<string, any> | undefined): string[] {
  if (!schema) return []
  const props = schema.properties || schema.parameters || {}
  return Object.keys(props)
}
/** 用户 2026-09-30：说明文字常带原始 markdown（例如以「# 调整本体建模范围」开头），直接铺在行里很"乱"。
 *  这里去掉标题井号、取第一段有效内容，并截到第一句（完整说明仍可在展开详情里看到）。 */
function cleanDescription(item: ToolItem): string {
  const raw = String(item.description || '').replace(/\r/g, '')
  if (!raw.trim()) return i18nT('暂无描述')
  const firstLine = raw
    .split('\n')
    .map((l) => l.replace(/^\s*#{1,6}\s*/, '').trim())
    .filter(Boolean)[0] || ''
  const oneSentence = firstLine.split(/(?<=[。；;])/)[0] || firstLine
  const cleaned = (oneSentence || firstLine).trim()
  // 说明的首行常常就是工具名本身（例如「调整本体建模范围」）→ 与名称重复，行内就不再重复显示。
  const name = String(item.name || '').trim()
  if (name && cleaned === name) return ''
  return cleaned
}

async function fetchTools() {
  loading.value = true
  try {
    const res = await api.toolManagement.list().catch(() => ({ tools: [] }))
    tools.value = (res?.tools || res?.data?.tools || []).map((t: ToolItem) => ({ ...t, key: t.tool_key }))
  } catch { tools.value = [] } finally { loading.value = false }
}

onMounted(fetchTools)
</script>

<template>
  <div class="panel">
    <!-- 用户 2026-09-30：
         ① 层筛选改用**平台统一分段控件**（统计跟在 TAB 文字后面，不在列表上方单独占一块）；
         ② 新增"用途（能力域）"筛选维度 —— 例如本体模型的增删改查 / 校验 / 搜索 / 数据库读写等；
         ③ 行内去掉花哨颜色；详情改为**弹框**。 -->
    <WorkbenchSegmentedTabs
      v-model="activeLayer"
      class="tool-layer-tabs"
      :options="layerTabOptions"
      :aria-label="$t('工具分层')"
      size="sm"
    />

    <div class="filter-bar">
      <a-input
        v-model:value="search"
        class="search-input"
        :placeholder="$t('搜索工具名或说明')"
        allow-clear
        size="small"
      />
      <a-select
        v-model:value="activeDomain"
        class="domain-select"
        size="small"
        :options="domainOptions"
      />
    </div>

    <a-spin :spinning="loading">
      <a-empty
        v-if="!filteredTools.length && !loading"
        :description="$t('暂无工具')"
      />
      <div
        v-else
        class="tool-list"
      >
        <div
          v-for="tool in pagedTools"
          :key="tool.tool_key"
          class="tool-row"
          :class="{ 'is-write': isWriteTool(tool) }"
        >
          <button
            class="tool-head"
            type="button"
            :title="$t('点击查看详情')"
            @click="openDetail(tool)"
          >
            <span class="tool-primary">
              <span class="layer-badge">{{ formatToolLayer(tool.tool_layer) }}</span>
              <span class="tool-name">{{ tool.name || tool.tool_key }}</span>
            </span>
            <span
              v-if="cleanDescription(tool)"
              class="tool-desc"
            >{{ cleanDescription(tool) }}</span>
            <span class="tool-secondary">
              <span
                class="mutate-dot"
                :class="isWriteTool(tool) ? 'is-write' : 'is-read'"
              >{{ isWriteTool(tool) ? $t('会改数据') : $t('只读') }}</span>
            </span>
          </button>
        </div>
      </div>
      <!-- 分页统一系统规范：antd a-pagination、size=small、不显示页大小、右对齐。 -->
      <div
        v-if="filteredTools.length > pageSize"
        class="pager"
      >
        <a-pagination
          v-model:current="page"
          v-model:page-size="pageSize"
          :total="filteredTools.length"
          size="small"
          :show-size-changer="true"
          :page-size-options="['10', '20', '50', '100']"
          :show-total="(total: number) => $t('共 \u007b0\u007d 项', [total])"
        />
      </div>
    </a-spin>

    <!-- 详情弹框（用户 2026-09-30：点工具即弹框查看详情，不再行内展开）。 -->
    <a-modal
      v-model:open="detailOpen"
      :title="detailTool?.name || detailTool?.tool_key || $t('工具详情')"
      :footer="null"
      width="560px"
      centered
    >
      <div
        v-if="detailTool"
        class="tool-detail"
      >
        <div class="detail-block">
          <span class="detail-label">{{ $t('用途：') }}</span>
          <span class="detail-text">{{ formatCapabilityDomain(detailTool.capability_domain) }}</span>
          <span class="detail-label">{{ $t('AI 调用：') }}</span>
          <span class="detail-text">{{ hasHarnessExposure(detailTool).label }}</span>
        </div>
        <div class="detail-block">
          <span class="detail-label">{{ $t('分层：') }}</span>
          <span class="detail-text">{{ formatToolLayer(detailTool.tool_layer) }}</span>
          <span class="detail-label">{{ $t('标识：') }}</span>
          <code class="tool-key">{{ detailTool.tool_key }}</code>
        </div>
        <div class="detail-block">
          <span class="detail-label">{{ $t('需要提供的参数（\u007b0\u007d）:', [schemaFieldNames(detailTool.input_schema).length]) }}</span>
          <span
            v-if="schemaFieldNames(detailTool.input_schema).length"
            class="detail-chips"
          >
            <span
              v-for="f in schemaFieldNames(detailTool.input_schema)"
              :key="f"
              class="detail-chip"
            >{{ f }}</span>
          </span>
          <span
            v-else
            class="detail-none"
          >{{ $t('无') }}</span>
        </div>
        <div class="detail-block">
          <span class="detail-label">{{ $t('返回内容:') }}</span>
          <span
            v-if="schemaFieldNames(detailTool.output_schema).length"
            class="detail-chips"
          >
            <span
              v-for="f in schemaFieldNames(detailTool.output_schema)"
              :key="f"
              class="detail-chip"
            >{{ f }}</span>
          </span>
          <span
            v-else
            class="detail-none"
          >{{ $t('无') }}</span>
        </div>
      </div>
    </a-modal>
  </div>
</template>

<style scoped>
.panel { display: flex; flex-direction: column; gap: 10px; }
.top-bar { display: flex; align-items: center; justify-content: space-between; gap: 12px; }
.filter-bar { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
.layer-tabs { display: flex; gap: 3px; flex-wrap: wrap; }
.layer-tab {
  display: inline-flex; align-items: center; gap: 4px;
  border: 1px solid #e2e8f0; border-radius: 7px; background: #fff;
  padding: 3px 8px; cursor: pointer; font-size: 12px; color: #475569;
}
.layer-tab:hover { border-color: #bfdbfe; color: #1d4ed8; }
.layer-tab.active { background: #eff6ff; border-color: #93c5fd; color: #1d4ed8; font-weight: 600; }
.layer-n { font-size: 11px; color: #94a3b8; }
.search-input { width: 200px; }
.total { font-size: 12px; color: #64748b; white-space: nowrap; }

.tool-list { display: grid; gap: 1px; background: #eef2f7; border: 1px solid #e2e8f0; border-radius: 10px; overflow: hidden; }
.tool-row { background: #fff; }
.tool-row.is-write { background: #fffbf5; }
.tool-row:not(:last-child) { border-bottom: 1px solid #f1f5f9; }

.tool-head {
  display: flex; align-items: center; gap: 10px;
  padding: 7px 11px; width: 100%; border: 0; background: transparent;
  cursor: pointer; text-align: left; font-size: 13px; line-height: 1.45;
}
.tool-head:hover { background: #f8fafc; }
.tool-row.is-open .tool-head { background: #f8fafc; }

.tool-primary { display: inline-flex; align-items: center; gap: 6px; min-width: 0; flex: 0 0 260px; }
.layer-badge { margin: 0; }
.tool-name { font-weight: 600; color: #0f172a; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.tool-key { font-size: 11px; color: #94a3b8; background: #f1f5f9; padding: 1px 5px; border-radius: 4px; white-space: nowrap; }

.tool-desc { flex: 1; min-width: 0; font-size: 12px; color: #64748b; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }

.tool-secondary { display: inline-flex; align-items: center; gap: 7px; flex: 0 0 auto; }
.mutate-dot { font-size: 10px; padding: 1px 5px; border-radius: 10px; font-weight: 600; }
.mutate-dot.is-write { background: #fff7ed; color: #c2410c; border: 1px solid #fed7aa; }
.mutate-dot.is-read { background: #f0fdf4; color: #15803d; border: 1px solid #bbf7d0; }
.domain { font-size: 11px; color: #94a3b8; }
.exposure { font-size: 11px; color: #94a3b8; border: 1px solid #e2e8f0; border-radius: 10px; padding: 0 6px; }

.expand-arrow { font-size: 12px; color: #94a3b8; flex: 0 0 auto; width: 18px; text-align: center; }

.tool-detail { padding: 8px 11px 10px 11px; display: grid; gap: 7px; border-top: 1px solid #f1f5f9; }
.detail-block { display: flex; align-items: baseline; gap: 6px; flex-wrap: wrap; }
.detail-label { font-size: 11px; font-weight: 600; color: #94a3b8; white-space: nowrap; }
.detail-chips { display: flex; flex-wrap: wrap; gap: 3px; }
.detail-chip { font-size: 11px; color: #334155; background: #f1f5f9; border: 1px solid #e2e8f0; border-radius: 5px; padding: 1px 6px; }
.detail-none { font-size: 11px; color: #cbd5e1; }
</style>
<style scoped>
/* 用户 2026-09-30：列表优化 —— 行更宽松（原来名称列被写死 260px、一行塞 7 样东西），
   并补上分页样式。技术信息已收进展开详情，这里同步调整排版。 */
.panel { gap: 12px; }
.tool-head { padding: 10px 12px; gap: 12px; }
.tool-primary { flex: 0 1 auto; min-width: 0; }
.tool-desc { font-size: 12.5px; line-height: 1.5; }
.pager { display: flex; justify-content: flex-end; padding-top: 10px; }
.detail-block { gap: 8px; }
.detail-text { font-size: 12px; color: #334155; }
</style>


<style scoped>
/* 用户 2026-09-30：工具列表**默认就要占满宽度** —— 之前根容器没有宽度约束，
   只有展开某个工具（多出内容）时才被内容撑开，表现为"点了某些 tool 之后宽度才展开"。
   这里显式占满父容器并允许收缩，宽度与是否展开无关。 */
.panel { width: 100%; min-width: 0; }
.tool-list { width: 100%; min-width: 0; }
.tool-row { min-width: 0; }
.tool-head { min-width: 0; }
.tool-primary { flex: 0 1 auto; }
.tool-desc { flex: 1 1 auto; }
</style>


<style scoped>
/* 用户 2026-09-30：行内**去掉花哨颜色** —— 层标签改为中性灰底文字（原来是蓝/紫/橙彩色 tag）。
   层筛选 TAB 与"用途"下拉也统一为平台观感。 */
.panel .layer-badge {
  display: inline-flex;
  align-items: center;
  flex: 0 0 auto;
  padding: 1px 8px;
  border-radius: 999px;
  background: #f1f5f9;
  color: #475569;
  font-size: 11.5px;
  line-height: 18px;
  white-space: nowrap;
}
.tool-layer-tabs { align-self: flex-start; }
.filter-bar {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}
.filter-bar .search-input { flex: 1 1 auto; min-width: 160px; }
.filter-bar .domain-select { flex: 0 0 auto; width: 150px; }
/* 分页统一系统规范：右对齐 */
.pager { display: flex; justify-content: flex-end; padding-top: 10px; }
</style>



<style scoped>
/* 用户 2026-09-30：**工具列表不要每一行的底色**。
   原来 `.tool-list { gap:1px; background:#eef2f7 }` 靠"网格缝隙"画出灰底，且 `.tool-row.is-write`
   还给了暖色底（#fffbf5）——现在一律改为**无底色**，只用细分隔线区分行。 */
.tool-list {
  display: block;
  gap: 0;
  background: transparent;
  border: 0;
  border-radius: 0;
}
.tool-row,
.tool-row.is-write { background: transparent; }
.tool-row:not(:last-child) { border-bottom: 1px solid #f1f5f9; }
.tool-head:hover { background: #f8fafc; }
</style>

<script setup>
import { computed, ref, watch } from 'vue'
import WorkbenchSegmentedTabs from './components/WorkbenchSegmentedTabs.vue'
import { DeleteOutlined, EditOutlined, PlusOutlined, ThunderboltOutlined } from '@ant-design/icons-vue'
import WorkbenchCanvasHeader from './components/WorkbenchCanvasHeader.vue'
import { t } from '@/i18n'

/**
 * 问数语义列表视图（用户 2026-09-25）：
 * 这一页原来是一张导图（X6 mindmap，与本体/流程画布保持一致），但问数语义本质是一份
 * 「术语 / 规则 / 指标」清单，导图没有额外信息量 —— 改成右侧栏里的**列表**。
 * 导图实现（WorkbenchAnalyticsSemanticWorkspace.vue + X6 依赖）**保留不删**，后面要用可切回。
 *
 * 契约与画布版保持一致（select-asset / create-asset / extract-assets / primary-action），
 * 另加画布版已预留、工作台已接好的 edit-asset / delete-asset（行内编辑与删除）。
 */
const props = defineProps({
  assets: { type: Array, default: () => [] },
  selectedAssetKey: { type: String, default: '' },
})

const emit = defineEmits([
  'select-asset',
  'create-asset',
  'extract-assets',
  'primary-action',
  'edit-asset',
  'delete-asset',
])

const typeGroups = [
  { value: 'term', label: t('业务术语') },
  { value: 'rule', label: t('业务规则') },
  { value: 'metric', label: t('指标卡片') },
]

function assetTypeLabel(type = '') {
  return typeGroups.find(item => item.value === type)?.label || t('问数资产')
}

function assetKey(asset = {}) {
  return `analytics-semantic-${asset.assetType || asset.asset_type}-${asset.id || asset.name || ''}`
}

const normalizedAssets = computed(() => (props.assets || []).map(item => ({
  ...item,
  assetType: item.assetType || item.asset_type || '',
  name: item.name || item.term || item.title || '',
  description: item.description || item.definition || '',
  aliases: Array.isArray(item.aliases) ? item.aliases : [],
  ontologyRefs: item.ontologyRefs || item.ontology_refs || [],
  fieldRefs: item.fieldRefs || item.field_refs || [],
  questionRefs: item.questionRefs || item.question_refs || [],
  evidenceRefs: item.evidenceRefs || item.evidence_refs || [],
  metadata: item.metadata || item.metadata_json || {},
  expression: item.expression || '',
  knowledgeTags: item.knowledgeTags
    || item.metadata?.smartqa?.knowledgeTags
    || item.metadata?.smartqa?.knowledge_tags
    || item.metadata?.tags
    || item.metadata_json?.tags
    || [],
})))

/** 顶栏统计：只显示有内容的类型（与画布版同口径）。 */
const stats = computed(() => typeGroups
  .map(group => ({
    key: group.value,
    label: group.label,
    value: normalizedAssets.value.filter(item => item.assetType === group.value).length,
  }))
  .filter(item => item.value > 0))

/**
 * 快捷筛选（用户 2026-09-25，仿资料库顶部）：
 * - 类型：业务术语 / 业务规则 / 指标卡片；
 * - 状态：资产状态（已确认 / 草稿）+ 同步状态（已同步 / 未同步 / 远端缺失）。
 * 只渲染**真的有数据**的桶（后端目前写入恒为 confirmed，状态维度多数项目只有一个桶），
 * 不摆永远为 0 的假选项。
 */
const typeFilter = ref('')
const statusFilter = ref('all')

const STATUS_LABELS = {
  confirmed: t('已确认'),
  draft: t('草稿'),
  synced: t('已同步'),
  unsynced: t('未同步'),
  remote_missing: t('远端缺失'),
}

/** 一条资产的"状态"：远端缺失 > 草稿 > 已同步 > 未同步 > 已确认（取第一个成立的真实信号）。 */
function assetStatus(asset = {}) {
  if (asset.remote_missing) return 'remote_missing'
  if ((asset.status || '') === 'draft') return 'draft'
  const sync = String(asset.sync_status || '')
  if (sync === 'synced') return 'synced'
  if (sync) return 'unsynced'
  return 'confirmed'
}

// 用户 2026-09-29：**去掉「全部」TAB**（没有意义）—— 只保留真的有数据的具体类型（业务术语/业务规则/指标卡片…）。
const typeFilters = computed(() => typeGroups
  .map(group => ({
    key: group.value,
    label: group.label,
    count: normalizedAssets.value.filter(item => item.assetType === group.value).length,
  }))
  .filter(option => option.count > 0))

// 保证 typeFilter 始终指向一个存在的类型（替代原先「全部」的默认语义）；类型集合变化后自动纠正。
watch(typeFilters, (list) => {
  if (!list.length) return
  if (!list.some(option => option.key === typeFilter.value)) typeFilter.value = list[0].key
}, { immediate: true })

const statusFilters = computed(() => {
  const buckets = new Map()
  for (const asset of normalizedAssets.value) {
    const key = assetStatus(asset)
    buckets.set(key, (buckets.get(key) || 0) + 1)
  }
  const options = [{ key: 'all', label: t('全部'), count: normalizedAssets.value.length }]
  for (const key of ['confirmed', 'draft', 'synced', 'unsynced', 'remote_missing']) {
    if (buckets.get(key)) options.push({ key, label: STATUS_LABELS[key], count: buckets.get(key) })
  }
  return options
})

const filteredAssets = computed(() => normalizedAssets.value.filter((asset) => {
  if (typeFilter.value !== 'all' && asset.assetType !== typeFilter.value) return false
  if (statusFilter.value !== 'all' && assetStatus(asset) !== statusFilter.value) return false
  return true
}))

/* 用户 2026-09-30：**加列表分页** —— 业务语义/业务规则条目一多就一屏铺完，难定位也不好读。
   口径：先对"筛选后的平铺列表"分页，再按类型分组渲染（分组只作用于当前页，行为可预期、实现简单）；
   切换类型/状态/页大小都回到第 1 页。 */
const page = ref(1)
const pageSize = ref(20)
const pagedAssets = computed(() => {
  const start = (page.value - 1) * pageSize.value
  return filteredAssets.value.slice(start, start + pageSize.value)
})
watch([typeFilter, statusFilter], () => { page.value = 1 })
watch(pageSize, () => { page.value = 1 })
/** 有些入口会传入完整资产列表并在外部切换类型：类型集合变化时也保证页码有效。 */
watch(() => filteredAssets.value.length, (len) => {
  const maxPage = Math.max(1, Math.ceil(len / pageSize.value))
  if (page.value > maxPage) page.value = maxPage
})

const groups = computed(() => typeGroups
  .map(group => ({
    ...group,
    items: pagedAssets.value.filter(item => item.assetType === group.value),
  }))
  .filter(group => group.items.length))

/** 行内摘要：术语看别名，规则看表达式/条件/标签，指标看表达式与维度。 */
function assetSummary(asset = {}) {
  if (asset.assetType === 'term') {
    const aliases = asset.aliases.length ? t('别名 {0}', [asset.aliases.join('、')]) : ''
    return aliases || asset.description || t('业务术语')
  }
  if (asset.assetType === 'rule') {
    const parts = [asset.expression, (asset.conditions || []).length ? t('{0} 个条件', [asset.conditions.length]) : ''].filter(Boolean)
    if (parts.length) return parts.join(' · ')
    const tags = asset.knowledgeTags.length ? t('标签 {0}', [asset.knowledgeTags.join('、')]) : ''
    return tags || asset.description || t('业务规则')
  }
  if (asset.assetType === 'metric') {
    const dimensions = asset.metadata?.dimensions || asset.metadata?.smartqa?.dimensions
    const dimensionText = Array.isArray(dimensions) && dimensions.length ? t('{0} 个维度', [dimensions.length]) : ''
    const parts = [asset.expression, dimensionText].filter(Boolean)
    return parts.join(' · ') || asset.description || t('集合级聚合指标')
  }
  return asset.description || ''
}

function refCount(asset = {}) {
  return [
    ...(asset.questionRefs || []),
    ...(asset.ontologyRefs || []),
    ...(asset.fieldRefs || []),
    ...(asset.evidenceRefs || []),
  ].length
}

function selectAsset(asset = {}) {
  emit('select-asset', {
    key: assetKey(asset),
    title: asset.name || t('未命名语义'),
    kind: assetTypeLabel(asset.assetType),
    summary: asset.description || '',
    nodeType: 'analytics-semantic-asset',
    analyticsSemanticType: asset.assetType,
    payload: asset,
    defaultDrawerTab: 'detail',
  })
}
</script>

<template>
  <section class="analytics-semantic-list">
    <!-- 用户 2026-09-29：页面逻辑与资料库对齐 —— ① 类型切换（业务术语/业务规则/指标卡片）置于页面**顶部**、
         水平居中；② 操作按钮（AI 提取 / 新增语义）放在它**下面**；③ **删除状态筛选整行**（没有意义）。 -->
    <!-- 用户 2026-09-30（按布局规范第 2 条纠正）：类型切换改用**平台共享**的 `WorkbenchSegmentedTabs`。
         原先是自写的 `.semantic-list-chip`（高 26px / 字 12px），比共享组件的 sm（28px / 13px）**偏小**，
         也不符合"禁止自写 TAB 样式"。居中由父级负责（外层 flex + justify-content:center），与下方内容间距 12px。 -->
    <div class="semantic-tabs-wrap">
      <WorkbenchSegmentedTabs
        v-model="typeFilter"
        :options="typeFilters"
        size="sm"
        :aria-label="$t('按类型筛选')"
      />
    </div>

    <WorkbenchCanvasHeader>
      <!-- 用户 2026-09-29：原先这里还有一行「业务术语 2 业务规则 7」统计，与顶部 TAB 上的数量**完全重复**，
           已删除（TAB 自带数量）。 -->
      <template #actions>
        <button
          type="button"
          class="semantic-list-action"
          :aria-label="$t('AI 提取问数语义')"
          @click="emit('extract-assets')"
        >
          <ThunderboltOutlined />
          <span>{{ $t('AI 提取') }}</span>
        </button>
        <button
          type="button"
          class="semantic-list-action semantic-list-action--primary"
          :aria-label="$t('新增问数语义')"
          @click="emit('create-asset')"
        >
          <PlusOutlined />
          <span>{{ $t('新增语义') }}</span>
        </button>
      </template>
    </WorkbenchCanvasHeader>

    <div class="semantic-list-body">

      <section
        v-for="group in groups"
        :key="group.value"
        class="semantic-list-group"
        :aria-label="group.label"
      >
        <header
          v-if="typeFilter === 'all'"
          class="semantic-list-group-head"
        >
          <strong>{{ group.label }}</strong>
          <span>{{ group.items.length }}</span>
        </header>
        <ul class="semantic-list-rows">
          <li
            v-for="asset in group.items"
            :key="assetKey(asset)"
            class="semantic-list-row"
            :class="{ 'is-selected': selectedAssetKey === assetKey(asset) }"
            role="button"
            tabindex="0"
            :aria-label="asset.name"
            @click="selectAsset(asset)"
            @keydown.enter.prevent="selectAsset(asset)"
            @keydown.space.prevent="selectAsset(asset)"
          >
            <span class="semantic-list-row-main">
              <strong>{{ asset.name || $t('未命名语义') }}</strong>
              <em>{{ assetSummary(asset) }}</em>
            </span>
            <span
              v-if="refCount(asset)"
              class="semantic-list-row-refs"
              :title="$t('关联引用 \u007b0\u007d 处', [refCount(asset)])"
            >
              {{ $t('\u007b0\u007d 处引用', [refCount(asset)]) }} </span>
            <span class="semantic-list-row-actions">
              <button
                type="button"
                :aria-label="$t('编辑')"
                :title="$t('编辑')"
                @click.stop="emit('edit-asset', asset)"
              >
                <EditOutlined />
              </button>
              <button
                type="button"
                :aria-label="$t('删除')"
                :title="$t('删除')"
                @click.stop="emit('delete-asset', asset)"
              >
                <DeleteOutlined />
              </button>
            </span>
          </li>
        </ul>
      </section>

      <!-- 用户 2026-09-30：列表分页（业务语义/业务规则条目多时不再一屏铺完）。
           **分页器不再按条目数隐藏** —— 原先 `v-if="filteredAssets.length > pageSize"`，
           条目少时整个分页器都不渲染，用户根本找不到分页入口；统一分页应与其它页面一致：常显。 -->
      <div
        class="semantic-list-pager"
      >
        <a-pagination
          v-model:current="page"
          v-model:page-size="pageSize"
          :total="filteredAssets.length"
          size="small"
          :show-size-changer="true"
          :page-size-options="['10', '20', '50', '100']"
          :show-quick-jumper="false"
          :show-total="(total) => $t('共 {0} 项', [total])"
        />
      </div>

      <!-- 正常不会走到这里（空模块由整幅能力页接管）；留一个兜底，避免空白 -->
      <div
        v-if="!groups.length"
        class="semantic-list-empty"
      >
        <h3>{{ normalizedAssets.length ? $t('没有符合筛选条件的语义') : $t('还没有问数语义') }}</h3>
        <p>{{ normalizedAssets.length ? $t('换个类型或状态试试。') : $t('点右上角「AI 提取」，或手动「新增语义」。') }}</p>
      </div>
    </div>
  </section>
</template>

<style scoped>
.analytics-semantic-list {
  position: relative;
  min-width: 0;
  min-height: 0;
  height: 100%;
  display: flex;
  flex-direction: column;
  overflow: hidden;
  background: #fff;
}

.semantic-list-stat {
  color: #94a3b8;
  font-size: 12px;
}

.semantic-list-action {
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
.semantic-list-action:hover { background: #eef2ff; border-color: #c7d2fe; color: #4338ca; }
.semantic-list-action--primary { border-color: #c7d2fe; color: #4f46e5; }

.semantic-list-body {
  flex: 1;
  min-height: 0;
  overflow: auto;
  padding: 6px 10px 16px;
}

/* 快捷筛选（仿资料库顶部）：小胶囊 + 数量，选中变靛蓝；无左侧竖条装饰。 */
.semantic-list-filters {
  display: grid;
  gap: 6px;
  padding: 2px 2px 6px;
}
.semantic-list-filter-row {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 6px;
}
.semantic-list-filter-label {
  color: #b6c2d1;
  font-size: 11.5px;
  min-width: 26px;
}
.semantic-list-chip {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  height: 24px;
  padding: 0 10px;
  border: 1px solid #e8ecf3;
  border-radius: 999px;
  background: #fff;
  color: #475569;
  font-size: 12px;
  cursor: pointer;
  transition: background-color .14s ease, border-color .14s ease, color .14s ease;
}
.semantic-list-chip span { color: #b6c2d1; font-size: 11px; }
.semantic-list-chip:hover { background: #eef2ff; border-color: #c7d2fe; color: #4338ca; }
.semantic-list-chip.active { border-color: #c7d2fe; background: #eef2ff; color: #4338ca; }
.semantic-list-chip.active span { color: #6366f1; }

.semantic-list-group { margin-top: 10px; }
.semantic-list-group-head {
  display: flex;
  align-items: baseline;
  gap: 6px;
  padding: 4px 6px 6px;
}
.semantic-list-group-head strong {
  color: #334155;
  font-size: 12.5px;
  font-weight: 600;
}
.semantic-list-group-head span {
  color: #b6c2d1;
  font-size: 11.5px;
}

.semantic-list-rows {
  list-style: none;
  margin: 0;
  padding: 0;
  display: grid;
  gap: 4px;
}
.semantic-list-row {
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
.semantic-list-row:hover { border-color: #dfe6f2; background: #fafbff; }
.semantic-list-row.is-selected { border-color: #c7d2fe; background: #f7f9ff; }
.semantic-list-row:focus-visible { outline: 2px solid #c7d2fe; outline-offset: 1px; }

.semantic-list-row-main {
  display: grid;
  gap: 2px;
  min-width: 0;
}
.semantic-list-row-main strong {
  color: #1f2937;
  font-size: 13px;
  font-weight: 600;
  line-height: 19px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.semantic-list-row-main em {
  color: #94a3b8;
  font-size: 12px;
  font-style: normal;
  line-height: 18px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.semantic-list-row-refs {
  color: #b6c2d1;
  font-size: 11.5px;
  white-space: nowrap;
}
.semantic-list-row-actions {
  display: inline-flex;
  align-items: center;
  gap: 2px;
  opacity: 0;
  transition: opacity .14s ease;
}
/* 行内动作只在 hover 时出现：选中行会打开右侧详情抽屉，抽屉会盖住行右侧，
   若"选中即常显"会出现看得见却点不到的假按钮（真机命中测试：按钮中心被抽屉的 <strong> 盖住）。 */
.semantic-list-row:hover .semantic-list-row-actions,
.semantic-list-row:focus-visible .semantic-list-row-actions { opacity: 1; }
.semantic-list-row-actions button {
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
.semantic-list-row-actions button:hover { background: #eef2ff; color: #4f46e5; }

.semantic-list-empty {
  display: grid;
  gap: 4px;
  justify-items: center;
  padding: 48px 16px;
  text-align: center;
}
.semantic-list-empty h3 {
  margin: 0;
  color: #334155;
  font-size: 14px;
  font-weight: 600;
}
.semantic-list-empty p {
  margin: 0;
  color: #94a3b8;
  font-size: 12.5px;
}
</style>

<style scoped>
/* 用户 2026-09-29 ②：问数语义的「业务术语 / 业务规则 / 指标卡片」切换改用**知识资产页面的分段控件样式**
   （灰底轨道 + 白色活动胶囊）；状态筛选同形，一并统一，避免两行长得不一样。
   同时把「AI 提取 / 新增语义」从胶囊改为**动作按钮**形态：32px 高、6px 圆角、明显描边/实心，与
   「主体动作给实心、次级给描边」的既有层级一致。 */
.semantic-list-filter-row {
  display: inline-flex;
  align-items: center;
  gap: 2px;
  padding: 2px;
  border-radius: 8px;
  background: #f1f5f9;
}
.semantic-list-filter-label {
  padding: 0 6px 0 4px;
  color: #94a3b8;
  font-size: 11.5px;
  background: transparent;
}
.semantic-list-chip {
  min-height: 26px;
  padding: 0 10px;
  border: 0;
  border-radius: 6px;
  background: transparent;
  color: #64748b;
  font-size: 12px;
  font-weight: 500;
  cursor: pointer;
  transition: background-color .14s ease, color .14s ease;
}
.semantic-list-chip:hover:not(.active) { background: rgba(255, 255, 255, .7); color: #4338ca; }
.semantic-list-chip.active {
  background: #fff;
  color: #4f46e5;
  font-weight: 600;
  box-shadow: 0 1px 2px rgba(15, 23, 42, .06);
}
.semantic-list-chip span { color: inherit; opacity: .75; }

.semantic-list-action {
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
.semantic-list-action:hover { background: #f8faff; border-color: #a5b4fc; color: #4338ca; }
.semantic-list-action--primary { border-color: #4f46e5; background: #4f46e5; color: #fff; }
.semantic-list-action--primary:hover { background: #4338ca; border-color: #4338ca; color: #fff; }
</style>

<style scoped>
/* 用户 2026-09-29 ②：问数语义顶部的「业务术语 / 业务规则 / 指标卡片」切换与资料库「用户上传 / 生成的产物」一致 ——
   都在顶部且**水平居中**（原来左对齐贴边）。状态筛选同形，一并居中，避免两行错位。 */
.semantic-list-filters {
  justify-items: center;
}
.semantic-list-filter-row {
  justify-content: center;
  width: 100%;
}
</style>

<style scoped>
/* 用户 2026-09-29：顶部类型切换（业务术语/业务规则/指标卡片）—— 与资料库同构：
   灰底轨道 + 白色活动胶囊，**水平居中**（原来在列表体内、且左对齐）。 */
.semantic-list-tabs {
  display: flex;
  width: max-content;
  margin: 12px auto 10px;
  padding: 2px;
  gap: 2px;
  border-radius: 8px;
  background: #f1f5f9;
}
/* 状态筛选整行已删除；原 .semantic-list-filter-row 轨道样式不再使用（保留无害）。 */
</style>

<style scoped>
/* 用户 2026-09-29：问数语义列表改为**正常列表**显示（不要卡片）。
   原样式的"卡片感"来自：每行 border 1px + radius 10px + 行间 gap 4px + padding 9/10。
   现在：去掉边框/圆角/投影与 gap，改为**行 + 细分割线**（贴近表格/清单的观感），
   hover 与选中用整行浅底表示，行高更紧凑；不改模板结构。 */
.semantic-list-rows {
  display: block;
  gap: 0;
  border-top: 1px solid #f1f3f7;
}
.semantic-list-row {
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
.semantic-list-row:hover { background: #f8fafc; }
.semantic-list-row.is-selected { background: #f5f7ff; }
.semantic-list-row .semantic-list-row-main { gap: 0; }
.semantic-list-row .semantic-list-row-main em {
  overflow: hidden;
  color: #94a3b8;
  font-size: 11.5px;
  font-style: normal;
  text-overflow: ellipsis;
  white-space: nowrap;
}
/* 分组标题也按清单样式收一下（原先是卡片组的小标题） */
.semantic-list-group-head { padding: 10px 12px 4px; }
</style>



<style scoped>
/* 用户 2026-09-30：列表分页容器（右栏窄栏里靠右对齐、与"共 N 条"分开）。 */
.semantic-list-pager {
  display: flex;
  align-items: center;
  justify-content: flex-end;
  gap: 10px;
  padding: 10px 2px 4px;
  border-top: 1px solid #f1f5f9;
  margin-top: 8px;
}
.semantic-list-pager-total { font-size: 12px; color: #94a3b8; white-space: nowrap; }
</style>




<style scoped>
/* 用户 2026-09-30：TAB 换成共享组件后，居中与下间距按规范给（父级负责居中；与内容间距 12px）。
   `a-pagination` 常显后，与列表的间距也统一 12px。 */
.semantic-tabs-wrap {
  display: flex;
  justify-content: center;
  margin-bottom: 12px;
}
.semantic-list-pager {
  display: flex;
  justify-content: flex-end;
  margin-top: 12px;
}
</style>

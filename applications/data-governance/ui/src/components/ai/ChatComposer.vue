<template>
    <div
      class="composer-shell"
      :class="{
        'is-dragging': isDragging,
      }"
    @dragover.prevent="isDragging = true"
    @dragleave.prevent="isDragging = false"
    @drop.prevent="handleDrop"
  >
    <div
      v-if="visibleUploadItems.length"
      class="upload-strip"
    >
      <!-- 用户 2026-10-16：一次上传几百个文件时，原来会把**每个**文件都摊成一行 chip，
           整个面板被顶满（真机截图：几百个「待发送」chip 排到屏幕外）。
           现在：顶部一行汇总（总数 / 上传中 / 失败）+ 批量移除，chip 区**限高可滚**。
           注意不要用左侧竖条装饰（用户全局口径）。 -->
      <div class="upload-strip-head">
        <span class="upload-strip-total">{{ $t('{0} 个文件待发送', [visibleUploadItems.length]) }}</span>
        <span v-if="uploadSummary.uploading" class="upload-strip-tag is-uploading">
          {{ $t('{0} 个上传中', [uploadSummary.uploading]) }}
        </span>
        <span v-if="uploadSummary.failed" class="upload-strip-tag is-failed">
          {{ $t('{0} 个失败', [uploadSummary.failed]) }}
        </span>
        <span class="upload-strip-spacer" />
        <button
          class="upload-strip-clear"
          type="button"
          @click="$emit('clearUploads')"
        >
          {{ $t('全部移除') }}
        </button>
      </div>
      <div
        class="upload-strip-body"
        :class="{ 'is-capped': visibleUploadItems.length > UPLOAD_CHIP_VISIBLE_LIMIT }"
      >
        <div
          v-for="item in visibleUploadItems"
          :key="item.id"
          class="upload-chip"
          :class="item.uploadStatus"
          :title="item.fileName"
        >
          <span class="upload-name">{{ item.fileName }}</span>
          <span class="upload-state">{{ uploadStateText(item) }}</span>
          <button
            v-if="item.uploadStatus === 'queued'"
            class="upload-remove"
            type="button"
            :title="$t('移除文件')"
            @click="$emit('removeUpload', item.id)"
          >
            ×
          </button>
        </div>
      </div>
    </div>

    <div class="composer">
      <input
        ref="fileInputEl"
        class="file-input"
        type="file"
        multiple
        @change="handleFileChange"
      >
      <div class="composer-input-wrap">
        <div
          v-if="showSlashSuggestions"
          class="slash-suggestion-panel"
          role="listbox"
          :aria-label="$t('AI 快捷指令')"
        >
          <button
            v-for="command in visibleSlashCommands"
            :key="command.key"
            type="button"
            class="slash-command-item"
            @mousedown.prevent="handleSlashCommand(command)"
          >
            <span class="slash-command-name">{{ command.label }}</span>
            <span class="slash-command-desc">{{ command.description }}</span>
          </button>
        </div>
        <div
          v-if="showMentionSuggestions"
          class="mention-suggestion-panel"
          role="listbox"
          :aria-label="$t('项目资源引用')"
        >
          <!-- 用户 2026-09-30（按截图反馈重做）：分类条在窄弹框里**撑满还装不下、标签竖着断行**，
               且它 inline-flex 吃光整行宽度 → 搜索框被压成 0 宽看不见。
               改为：**分类＝紧凑下拉**（一项显示"全部 (57)"），**搜索框同排占满剩余**（一行搞定，不换行）；
               类型不再用分组标题表达（下拉已选定类型），改在每条右侧给一个小标签。 -->
          <div class="mention-toolbar">
            <a-select
              v-model:value="mentionTypeFilter"
              class="mention-type-select"
              size="small"
              :options="mentionTypeSelectOptions"
              :dropdown-match-select-width="false"
              @mousedown.stop
            />
            <a-input
              v-model:value="mentionPanelSearch"
              class="mention-search"
              :placeholder="$t('搜索资源')"
              allow-clear
              size="small"
              @mousedown.stop
            />
          </div>
          <div class="mention-list">
            <button
              v-for="resource in pagedMentionResources"
              :key="contextRefKey(resource)"
              type="button"
              class="mention-resource-item"
              @mousedown.prevent="selectMentionResource(resource)"
            >
              <span class="mention-resource-title">{{ resource.label || resource.title || resource.id }}</span>
              <span class="mention-resource-desc">{{ mentionItemDescription(resource) }}</span>
              <span class="mention-resource-type">{{ contextRefTypeLabel(resource.type || 'resource') }}</span>
            </button>
          </div>
          <span
            v-if="mentionFilteredCount === 0"
            class="mention-empty"
          >
            {{ (mentionPanelSearch || mentionQuery) ? $t('没有找到可引用资源') : $t('当前项目暂无可引用资源') }}
          </span>
          <!-- 用户 2026-09-30：**分页**（规范 §4：统一 antd a-pagination、显示页大小、右对齐、共 N 项）。 -->
          <div
            v-if="mentionFilteredCount > mentionPageSize"
            class="mention-pager"
          >
            <a-pagination
              v-model:current="mentionPage"
              v-model:page-size="mentionPageSize"
              :total="mentionFilteredCount"
              size="small"
              :show-size-changer="true"
              :page-size-options="['10', '20', '50', '100']"
              :show-total="(total) => $t('共 \u007b0\u007d 项', [total])"
              @change="handleMentionPageChange"
            />
          </div>
        </div>
        <span
          v-if="!editorText.trim()"
          class="editor-placeholder"
          aria-hidden="true"
        >{{ editorPlaceholder }}</span>
        <div
          ref="editorEl"
          class="c-input c-input-editor"
          :contenteditable="askCardActive ? 'false' : 'true'"
          role="textbox"
          aria-multiline="true"
          @keydown="handleEditorKeydown"
          @keyup="syncMentionFromCaret"
          @click="syncMentionFromCaret"
          @input="handleEditorInput"
          @focus="handleInputFocus"
          @blur="handleInputBlur"
          @paste="handlePaste"
        />
      </div>
      <!-- 底行（DSH 输入卡片的下半部分）：左侧＝上传文件 / 技能下拉 / 引用资源，右侧＝发送。
           用户 2026-09-25：上传按钮从左上方移到这里作为第一个；发送也并入本行。 -->
      <div
        class="composer-row"
        data-onboarding="ai-composer-tools"
        data-ai-guide="ai-composer-tools"
      >
        <div class="composer-row-tools">
          <a-tooltip :title="$t('上传文件')">
            <button
              class="c-btn c-tool c-add"
              type="button"
              :aria-label="$t('上传文件')"
              :disabled="askCardActive"
              @click="openFilePicker"
            >
              <svg
                viewBox="0 0 16 16"
                fill="none"
                stroke="currentColor"
                stroke-width="1.4"
                class="c-tool-icon"
              >
                <path d="M8 3.5v9M3.5 8h9" stroke-linecap="round" />
              </svg>
            </button>
          </a-tooltip>
          <a-dropdown
            v-model:open="skillMenuOpen"
            trigger="click"
            placement="topLeft"
          >
            <button
              class="c-btn c-tool c-chip"
              type="button"
              :aria-label="$t('选择技能')"
              @click="openSkillMenu"
            >
              <!-- 用户 2026-10-08：技能前面的星星图标去掉，只留文案 + 下拉箭头 -->
              <span class="c-chip-label">{{ $t('技能') }}</span>
              <svg
                viewBox="0 0 12 12"
                fill="none"
                stroke="currentColor"
                stroke-width="1.4"
                class="c-chip-chevron"
              >
                <path d="M3 4.5L6 7.5L9 4.5" stroke-linecap="round" stroke-linejoin="round" />
              </svg>
            </button>
            <template #overlay>
              <!-- 技能快选面板（用户 2026-09-25）：可搜索、列表限高内滚动、底部管理/上传入口 -->
              <div class="skill-menu" @click.stop>
                <div class="skill-menu-search-wrap">
                  <input
                    v-model="skillQuery"
                    class="skill-menu-search"
                    type="search"
                    :placeholder="$t('搜索技能')"
                    :aria-label="$t('搜索技能')"
                  />
                </div>
                <div class="skill-menu-list">
                  <button
                    v-for="option in filteredSkillOptions"
                    :key="option.id"
                    class="skill-menu-item"
                    type="button"
                    @click="selectSkillOption(option)"
                  >
                    <span class="skill-menu-item-label">{{ option.label }}</span>
                    <span
                      v-if="option.subtitle"
                      class="skill-menu-item-desc"
                    >{{ option.subtitle }}</span>
                  </button>
                  <p
                    v-if="!filteredSkillOptions.length"
                    class="skill-menu-empty"
                  >
                    {{ skillQuery ? $t('没有匹配的技能') : $t('暂无可选技能') }}
                  </p>
                </div>
                <div class="skill-menu-footer">
                  <button
                    class="skill-menu-manage"
                    type="button"
                    @click="openSkillCatalogFromMenu"
                  > {{ $t('管理技能 / 上传') }} </button>
                </div>
              </div>
            </template>
          </a-dropdown>
          <a-tooltip :title="$t('引用项目资源：数据源 / 本体对象 / 知识资产 / 文件…')">
            <button
              class="c-btn c-tool c-chip"
              type="button"
              :aria-label="$t('引用资源')"
              @click="startMention"
            >
              <span class="c-chip-at">@</span>
              <span class="c-chip-label">{{ $t('引用资源') }}</span>
            </button>
          </a-tooltip>
        </div>
        <div class="send-action-wrap">
        <!-- 用户 2026-10-08：**会话级模型快捷切换**（对齐 deepseek-harness）——位于发送按钮左侧。
             显示本会话当前生效的模型；点开可切换（下一轮生效）/ 恢复跟随平台默认 /
             把当前模型设为平台默认 / 进入完整「大模型配置」。 -->
        <!-- The platform owns the model: its settings choose it per domain, so the
             fused composer does not offer a second, DataGov-only model list. -->
        <ComposerModelChip v-if="!fusionShell" :conversation-id="conversationId" />
        <!-- 自动填入后的那句常驻悬浮提示已去掉（用户 2026-09-25）：
             预填是常态操作，不需要再挂一个气泡解释它。 -->

        <button
          v-if="fusionShell && canSend"
          class="c-btn c-platform"
          type="button"
          :title="$t('用平台智能体回答')"
          @click="$emit('platformSend')"
        >
          {{ $t('平台智能体') }}
        </button>
        <button
          v-if="!loading"
          class="c-btn c-send"
          type="button"
          :disabled="askCardActive || !canSend"
          :title="$t('发送')"
          @click="handleSend"
        >
          <svg
            viewBox="0 0 24 24"
            fill="none"
            stroke="currentColor"
            stroke-width="2"
            class="c-icon"
          >
            <line
              x1="22"
              y1="2"
              x2="11"
              y2="13"
            />
            <polygon points="22 2 15 22 11 13 2 9 22 2" />
          </svg>
        </button>
        <button
          v-else-if="loading"
          class="c-btn c-stop"
          type="button"
          :title="$t('停止生成')"
          :aria-label="$t('停止生成')"
          @click="$emit('stop')"
        >
          <span
            class="c-stop-icon"
            aria-hidden="true"
          />
        </button>
        <button
          v-else
          class="c-btn c-send"
          type="button"
          :disabled="askCardActive || !canSend"
          :title="$t('发送')"
          @click="handleSend"
        >
          <svg
            viewBox="0 0 24 24"
            fill="none"
            stroke="currentColor"
            stroke-width="2"
            class="c-icon"
          >
            <line
              x1="22"
              y1="2"
              x2="11"
              y2="13"
            />
            <polygon points="22 2 15 22 11 13 2 9 22 2" />
          </svg>
        </button>
        </div>
      </div>
    </div>
  </div>
</template>

<script setup lang="ts">
import { computed, nextTick, onMounted, ref, watch } from 'vue'
// 用户 2026-09-30：分类 TAB 用共享分段组件（规范 §2：禁止自写 .xxx-tabs）。
import WorkbenchSegmentedTabs from '@/views/project-workbench/components/WorkbenchSegmentedTabs.vue'
import { t as i18nT } from '@/i18n'
// 用户 2026-10-08：**会话级模型快捷切换**（对齐 deepseek-harness）——放在发送按钮左侧。
// 组件自己读 `/v1/ai/conversations/{id}/model`（当前绑定 + 候选人），切换只影响本会话，
// 下一轮生效；完整「大模型配置」仍走右栏标签 platform.llm。
const fusionShell = import.meta.env.VITE_DATAGOV_SHELL === 'ontoplato'
import ComposerModelChip from './ComposerModelChip.vue'

const props = defineProps<{
  modelValue: string
  loading?: boolean
  waitingForUserInput?: boolean
  askCardActive?: boolean
  canSendWithoutText?: boolean
  autoPrefilled?: boolean
  surfaceActive?: boolean
  uploadItems?: any[]
  contextRefs?: any[]
  mentionResourceSuggestions?: any[]
  /** 服务端分页总数；未传时退回组件内客户端分页。 */
  mentionResourceTotal?: number
  /** 服务端分页每页条数。 */
  mentionResourcePageSize?: number
  /** 当前会话 id（会话级模型切换需要；为空时模型入口退化成纯读数）。 */
  conversationId?: string
}>()

const emit = defineEmits<{
  (e: 'update:modelValue', v: string): void
  (e: 'send'): void
  (e: 'platformSend'): void
  (e: 'queue'): void
  (e: 'stop'): void
  (e: 'uploadFiles', files: File[]): void
  (e: 'removeUpload', id: string): void
  // 批量移除待发送文件（用户 2026-10-16：一次上传几百个文件后要能一键清空队列）
  (e: 'clearUploads'): void
  (e: 'searchMentionResources', payload: {
    query: string
    trigger: string
    page?: number
    page_size?: number
    resource_types?: string[]
  }): void
  (e: 'addContextRef', resource: any): void
  (e: 'removeContextRef', key: string): void
  (e: 'draftPrefilled'): void
  (e: 'openSkillCatalog'): void
}>()

const editorEl = ref<HTMLElement | null>(null)
const fileInputEl = ref<HTMLInputElement | null>(null)
const slashPanelDismissed = ref(false)
const isDragging = ref(false)
// 内容可编辑区的纯文本镜像（@引用芯片映射回「@label」），作为本地事实源。
const editorText = ref('')
const canSend = computed(() => Boolean(editorText.value.trim() || props.canSendWithoutText))
const visibleUploadItems = computed(() => (props.uploadItems || []).filter((item: any) => item.uploadStatus !== 'uploaded'))

/** 超过这个数量就把 chip 区限高可滚（用户 2026-10-16：几百个文件不能摊满整屏）。 */
const UPLOAD_CHIP_VISIBLE_LIMIT = 12

/** 待发送队列的汇总（总数 / 上传中 / 失败）——顶部一行讲清楚，不用逐个数 chip。 */
const uploadSummary = computed(() => {
  const items = visibleUploadItems.value
  return {
    total: items.length,
    uploading: items.filter((item: any) => item.uploadStatus === 'uploading').length,
    failed: items.filter((item: any) => item.uploadStatus === 'failed').length,
  }
})
const contextRefs = computed(() => props.contextRefs || [])
const mentionResourceSuggestions = computed(() => props.mentionResourceSuggestions || [])
const mentionTypeFilter = ref('all')
// 用户 2026-09-30：引用资源弹框的**可见搜索框**、**分页**状态（资源多时否则翻不到）。
const mentionPanelSearch = ref('')
const mentionPage = ref(1)
const mentionPageSize = ref(props.mentionResourcePageSize || 10)
/** 过滤后的总数（供分页器与"共 N 项"使用）。 */
const mentionFilteredCount = ref(0)

/** 用户 2026-09-30：分类下拉的选项（"全部 (57)" 这种紧凑写法，避免窄弹框里标签断行）。 */
const mentionTypeSelectOptions = computed(() => (mentionTypeOptions.value || []).map((item: any) => ({
  value: item.key,
  label: `${item.label} (${item.count})`,
})))

/** 服务端分页是否启用：父级传入 total 即启用；否则保留旧的客户端分页。 */
const serverPaginated = computed(() => props.mentionResourceTotal !== undefined)

/** 分页后的**扁平**列表（分类下拉已表达类型，不再分组；每条右侧给类型小标签）。 */
const pagedMentionResources = computed(() => {
  if (serverPaginated.value) {
    // 服务端已按 query / type / page / page_size 返回当前页，不能再二次切片。
    mentionFilteredCount.value = Number(props.mentionResourceTotal || 0)
    return mentionResourceOnly.value
  }
  const typeFilter = mentionTypeFilter.value
  const typed = (mentionPanelSearch.value || mentionQuery.value || "").trim().toLowerCase()
  const filtered = mentionResourceOnly.value.filter((r: any) => {
    if (typeFilter !== "all" && (r.type || "resource") !== typeFilter) return false
    if (!typed) return true
    const haystack = [r.label, r.title, r.subtitle, r.description, r.reason, r.id, r.resource_id]
      .filter(Boolean).join(" ").toLowerCase()
    return haystack.includes(typed)
  })
  mentionFilteredCount.value = filtered.length
  const start = (mentionPage.value - 1) * mentionPageSize.value
  return filtered.slice(start, start + mentionPageSize.value)
})

function mentionResourceTypesForRequest(): string[] | undefined {
  return mentionTypeFilter.value === 'all' ? undefined : [mentionTypeFilter.value]
}

function emitMentionPageSearch(page: number) {
  emit('searchMentionResources', {
    query: (mentionPanelSearch.value || mentionQuery.value || '').trim(),
    trigger: '@',
    page,
    page_size: mentionPageSize.value,
    resource_types: mentionResourceTypesForRequest(),
  })
}

function handleMentionPageChange(page: number, pageSize: number) {
  mentionPage.value = page
  mentionPageSize.value = pageSize
  if (serverPaginated.value) emitMentionPageSearch(page)
}

/** 单行描述：把长文/换行压成一行（超出由 CSS 省略），避免每条都占 2~3 行。 */
function mentionItemDescription(resource: any) {
  let raw = String(resource?.subtitle || resource?.description || resource?.reason || "").trim()
  // 用户 2026-09-30：描述常以类型名开头（如「Skill / 用于…」），而右侧已有类型标签 → 去掉这段重复前缀。
  raw = raw.replace(/^([^/]{1,12})\s*\/\s*/, (m, head) => {
    const label = String(head || "").trim().toLowerCase()
    const type = String(resource?.type || "resource").toLowerCase()
    return (type.includes(label) || label.includes(type) || label === "skill") ? "" : m
  })
  return raw.replace(/\\s+/g, " ")
}
watch(mentionTypeFilter, () => {
  mentionPage.value = 1
  if (serverPaginated.value) emitMentionPageSearch(1)
})
let mentionPanelSearchTimer: ReturnType<typeof setTimeout> | undefined
watch(mentionPanelSearch, () => {
  mentionPage.value = 1
  if (!serverPaginated.value) return
  if (mentionPanelSearchTimer) clearTimeout(mentionPanelSearchTimer)
  mentionPanelSearchTimer = setTimeout(() => emitMentionPageSearch(1), 300)
})
watch(() => props.mentionResourcePageSize, (size) => {
  if (size && size !== mentionPageSize.value) mentionPageSize.value = size
})
// 技能已从 @ 引用里抽离（用户 2026-09-25：技能改由卡片底行的技能下拉承担），
// 所以这里不再列 skill —— 既不出现筛选 chip，也不会在 @ 列表里被查看。
// 用户 2026-10-19：上面这条口径此前**只在类型下拉的 mentionTypeOrder 里生效**，列表本身
// 仍按 props 原样展示（后端返回里 skill 排在最前）→ 截图里 @ 弹框默认全是 Skill。
// 这里统一从 @ 面板的数据源里剔除 skill；底行「技能」下拉仍读原始建议（按 type==='skill' 过滤）。
const mentionResourceOnly = computed(() => mentionResourceSuggestions.value
  .filter((r: any) => String(r?.type || '') !== 'skill'))
const mentionTypeOrder = ['datasource', 'ontology_object', 'ontology_attribute', 'ontology_relationship', 'knowledge_object', 'knowledge_term', 'knowledge_rule', 'knowledge_relation', 'knowledge_flow', 'source_material', 'mapping_rule', 'business_question', 'analytics_semantic', 'file', 'artifact']
const mentionTypeOptions = computed(() => {
  const counts: Record<string, number> = {}
  for (const r of mentionResourceOnly.value) {
    const t = r.type || 'resource'
    counts[t] = (counts[t] || 0) + 1
  }
  const total = mentionResourceOnly.value.length
  const types = [{ key: 'all', label: i18nT('全部'), count: total }]
  for (const key of mentionTypeOrder) {
    if (counts[key] && counts[key] > 0) {
      types.push({ key, label: contextRefTypeLabel(key), count: counts[key] })
    }
  }
  return types
})
const groupedMentionSuggestions = computed(() => {
  // 用户 2026-09-30：引用资源弹框加**可见搜索框**与**分页**（资源太多时否则翻不到、也引用不了）。
  // 过滤链：分类 TAB → 搜索词（面板内搜索框优先，其次沿用 @ 后面输入的词）→ 分页 → 分组。
  const typeFilter = mentionTypeFilter.value
  const typed = (mentionPanelSearch.value || mentionQuery.value || '').trim().toLowerCase()
  const filtered = mentionResourceOnly.value.filter((r: any) => {
    if (typeFilter !== 'all' && (r.type || 'resource') !== typeFilter) return false
    if (!typed) return true
    const haystack = [r.label, r.title, r.subtitle, r.description, r.reason, r.id, r.resource_id]
      .filter(Boolean).join(' ').toLowerCase()
    return haystack.includes(typed)
  })
  mentionFilteredCount.value = filtered.length
  const start = (mentionPage.value - 1) * mentionPageSize.value
  const pageItems = filtered.slice(start, start + mentionPageSize.value)
  const groups: Record<string, { type: string; label: string; items: any[] }> = {}
  for (const r of pageItems) {
    const t = r.type || 'resource'
    if (!groups[t]) groups[t] = { type: t, label: contextRefTypeLabel(t), items: [] }
    groups[t].items.push(r)
  }
  // 用户 2026-09-30（BUG 修复）：原来最后是 `mentionTypeOrder.filter(k => groups[k])` ——
  // 只保留**已知类型**，于是"当前页里恰好全是未知类型"时整页被丢掉（实测：分页器显示共 57 项，
  // 列表却一条都不渲染）。改为：已知类型按既定顺序在前，**未知类型追加在后**，一条都不丢。
  const known = mentionTypeOrder.filter(k => groups[k])
  const rest = Object.keys(groups).filter(k => !mentionTypeOrder.includes(k))
  return [...known, ...rest].map(k => groups[k])
})
const slashCommands = [
  {
    key: 'inventory',
    label: i18nT('/盘点项目依据'),
    keywords: ['盘点', '依据', 'inventory'],
    description: i18nT('检查数据源、知识资产、业务问题、本体、映射和报告缺口'),
    prompt: i18nT('请盘点当前项目依据并指出真实缺口。'),
  },
  {
    key: 'semantic-material',
    label: i18nT('/提取知识'),
    keywords: ['语义', '素材', '知识', 'material'],
    description: i18nT('从资料中提取对象、关系、术语、规则和业务流程'),
    prompt: i18nT('请从当前项目资料和数据源中提取知识。'),
  },
  {
    key: 'ontology',
    label: i18nT('/生成本体'),
    keywords: ['本体', '对象', 'ontology'],
    description: i18nT('基于知识资产、业务问题和数据结构生成对象与属性'),
    prompt: i18nT('请基于当前项目依据生成或增量更新本体模型。'),
  },
  {
    key: 'relation',
    label: i18nT('/构建关系'),
    keywords: ['关系', '路径', 'relation'],
    description: i18nT('补齐对象关系、业务谓词和关系数据生成规则'),
    prompt: i18nT('请基于当前项目依据识别并补齐全部本体对象之间的业务关系。'),
  },
  {
    key: 'question-validation',
    label: i18nT('/验证业务问题'),
    keywords: ['验证', '问题', 'question'],
    description: i18nT('检查业务问题可回答性并给出缺口修复建议'),
    prompt: i18nT('请验证当前项目的全部业务问题并保存结果。'),
  },
  {
    key: 'report',
    label: i18nT('/生成建模报告'),
    keywords: ['报告', '健康', 'report'],
    description: i18nT('生成建模质量、依据完整度和同步准备度报告'),
    prompt: i18nT('请生成当前项目的建模报告。'),
  },
  {
    key: 'sync-check',
    label: i18nT('/同步前检查'),
    keywords: ['同步', '发布', 'sync'],
    description: i18nT('检查是否具备同步到目标系统的发布条件'),
    prompt: i18nT('请检查当前项目的数据同步准备情况。'),
  },
]
const slashQuery = computed(() => {
  const value = editorText.value
  const match = value.match(/(?:^|\s)\/([^\s/]*)$/)
  return match ? match[1].trim().toLowerCase() : ''
})
const slashActive = computed(() => /(?:^|\s)\/([^\s/]*)$/.test(editorText.value))
const visibleSlashCommands = computed(() => {
  if (!slashActive.value) return []
  const query = slashQuery.value
  if (!query) return slashCommands
  return slashCommands.filter((command) => {
    const haystack = [command.label, command.description, ...command.keywords].join(' ').toLowerCase()
    return haystack.includes(query)
  })
})
const showSlashSuggestions = computed(() => !slashPanelDismissed.value && visibleSlashCommands.value.length > 0)
/**
 * 用户 2026-10-19：@ 引用弹框改为**按光标位置**判定（原来只匹配整段文本最末尾的 `/(?:^|\s)@…$/`）：
 * 用户在已输入的文字中间移动光标再打 @ 时也要弹；且 @ 前面**不要求空格**，字符后紧邻输入 @ 同样触发。
 */
const mentionCaretState = ref<{ active: boolean; query: string; atIndex: number }>({ active: false, query: '', atIndex: 0 })
const mentionPanelDismissed = ref(false)
const mentionQuery = computed(() => mentionCaretState.value.query)
const showMentionSuggestions = computed(() => mentionCaretState.value.active && !mentionPanelDismissed.value)
const editorPlaceholder = computed(() => {
  if (props.waitingForUserInput) return i18nT('输入回复并继续')
  if (props.loading) return i18nT('AI 正在处理，可继续输入（Enter 排队发送）...')
  // 提示词精简（用户 2026-09-25）：原文案过长会被横向截断（"Enter/Shift+Enter、/ 指令、@ 引用"全塞一行）。
  // 只保留最关键的发送方式，"/ 指令"与"@ 引用"由下方工具按钮承担发现性。
  return i18nT('输入消息，Enter 发送，Shift+Enter 换行')
})

function contextRefKey(item: any) {
  return `${item?.type || 'resource'}:${item?.id || item?.resource_id || item?.key || item?.label || item?.title || ''}`
}

function contextRefTypeLabel(type: string) {
  const labels: Record<string, string> = {
    skill: 'Skill',
    datasource: i18nT('数据源'),
    table: '表',
    field: '字段',
    ontology_model: i18nT('本体'),
    ontology_object: i18nT('对象'),
    ontology_attribute: i18nT('属性'),
    ontology_relationship: i18nT('关系'),
    knowledge_object: i18nT('知识对象'),
    knowledge_term: i18nT('术语'),
    knowledge_rule: i18nT('规则'),
    knowledge_relation: i18nT('知识关系'),
    knowledge_flow: i18nT('流程'),
    source_material: i18nT('原始资料'),
    mapping_rule: i18nT('映射规则'),
    business_question: i18nT('业务问题'),
    analytics_semantic: i18nT('问数语义'),
    file: i18nT('文件'),
    artifact: i18nT('产物'),
  }
  return labels[type] || i18nT('资源')
}

// —— 内容可编辑区：DOM 为事实源，@引用芯片是原生行内元素，不再叠加 backdrop ——
function escapeHtml(s: string) {
  return s.replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
}

function escapeRegExp(s: string) {
  return s.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')
}

function textToHtml(s: string) {
  return escapeHtml(s).replace(/\n/g, '<br>')
}

function buildEditorHtml(text: string) {
  const labels = contextRefs.value
    .map(r => String(r.label || r.title || r.id || ''))
    .filter(Boolean)
    .sort((a, b) => b.length - a.length)
  if (!labels.length) return textToHtml(text)
  const escaped = labels.map(escapeRegExp)
  const pattern = new RegExp(`@(?:${escaped.join('|')})`, 'g')
  const parts: string[] = []
  let last = 0
  for (const m of text.matchAll(pattern)) {
    if (m.index > last) parts.push(textToHtml(text.slice(last, m.index)))
    const label = m[0].slice(1)
    parts.push(`<span class="inline-chip" contenteditable="false" data-label="${escapeHtml(label)}">${escapeHtml(m[0])}</span>`)
    last = m.index + m[0].length
  }
  if (last < text.length) parts.push(textToHtml(text.slice(last)))
  return parts.join('')
}

function editorPlainText() {
  const el = editorEl.value
  if (!el) return ''
  let text = ''
  const walk = (node: Node) => {
    if (node.nodeType === Node.TEXT_NODE) {
      text += node.nodeValue || ''
      return
    }
    if (node.nodeType === Node.ELEMENT_NODE) {
      const tag = (node as HTMLElement).tagName?.toLowerCase()
      if (tag === 'br') {
        text += '\n'
        return
      }
      if (tag === 'div' || tag === 'p') {
        for (const child of Array.from(node.childNodes)) walk(child)
        text += '\n'
        return
      }
      for (const child of Array.from(node.childNodes)) walk(child)
    }
  }
  for (const child of Array.from(el.childNodes)) walk(child)
  return text
}

/** 把 DOM 节点/文档片段转成与 `editorPlainText()` 同口径的纯文本（芯片文本、<br> 都算进去）。 */
function plainTextFromNode(root: Node): string {
  let text = ''
  const walk = (node: Node) => {
    if (node.nodeType === Node.TEXT_NODE) {
      text += node.nodeValue || ''
      return
    }
    if (node.nodeType !== Node.ELEMENT_NODE && node.nodeType !== Node.DOCUMENT_FRAGMENT_NODE) return
    const tag = node.nodeType === Node.ELEMENT_NODE ? (node as HTMLElement).tagName?.toLowerCase() : ''
    if (tag === 'br') {
      text += '\n'
      return
    }
    for (const child of Array.from(node.childNodes)) walk(child)
    if (tag === 'div' || tag === 'p') text += '\n'
  }
  walk(root)
  return text
}

/** 当前光标**之前**的纯文本（不含光标之后的正文）。 */
function plainTextBeforeCaret(): string {
  const el = editorEl.value
  const selection = window.getSelection()
  if (!el || !selection || !selection.rangeCount) return ''
  const range = selection.getRangeAt(0)
  if (!el.contains(range.startContainer)) return ''
  const prefixRange = document.createRange()
  prefixRange.selectNodeContents(el)
  try {
    prefixRange.setEnd(range.startContainer, range.startOffset)
  } catch {
    return ''
  }
  return plainTextFromNode(prefixRange.cloneContents())
}

/**
 * 光标前若正停在 `@query` 上，返回覆盖这段 `@query` 的 DOM Range（用于精确替换）。
 * 只处理同一个文本节点内的 `@query`（query 不含空白，正常输入一定在同一文本节点里）。
 */
function caretRangeForMention(): Range | null {
  const selection = window.getSelection()
  if (!selection || !selection.rangeCount) return null
  const range = selection.getRangeAt(0)
  if (!range.collapsed) return null
  const node = range.startContainer
  if (node.nodeType !== Node.TEXT_NODE) return null
  const beforeCaret = (node.nodeValue || '').slice(0, range.startOffset)
  const match = beforeCaret.match(/@([^\s@]*)$/)
  if (!match) return null
  const mentionRange = document.createRange()
  mentionRange.setStart(node, range.startOffset - match[0].length)
  mentionRange.setEnd(node, range.startOffset)
  return mentionRange
}

/** 把光标放回「纯文本第 N 个字符」的位置（重渲染编辑器 DOM 后恢复位置用）。 */
function setCaretByPlainTextOffset(targetOffset: number): void {
  const el = editorEl.value
  const selection = window.getSelection()
  if (!el || !selection) return
  const range = document.createRange()
  let remaining = Math.max(0, targetOffset)
  let placed = false
  const walk = (node: Node) => {
    if (placed) return
    if (node.nodeType === Node.TEXT_NODE) {
      const length = (node.nodeValue || '').length
      if (remaining <= length) {
        range.setStart(node, remaining)
        range.collapse(true)
        placed = true
        return
      }
      remaining -= length
      return
    }
    if (node.nodeType !== Node.ELEMENT_NODE) return
    const tag = (node as HTMLElement).tagName?.toLowerCase()
    if (tag === 'br') {
      if (remaining === 0) {
        range.setStartBefore(node)
        range.collapse(true)
        placed = true
        return
      }
      remaining -= 1
      return
    }
    for (const child of Array.from(node.childNodes)) {
      walk(child)
      if (placed) return
    }
    if ((tag === 'div' || tag === 'p') && !placed && remaining === 0) {
      range.setStartAfter(node)
      range.collapse(true)
      placed = true
    }
  }
  walk(el)
  if (!placed) {
    range.selectNodeContents(el)
    range.collapse(false)
  }
  selection.removeAllRanges()
  selection.addRange(range)
}

/**
 * 同步 @ 引用弹框状态：**以光标前的文本为准**（不是整段文本末尾）。
 * 用户 2026-10-19：支持在已输入文字中间、或字符后紧邻输入 @；@ 前不要求空格。
 */
function syncMentionFromCaret() {
  if (props.askCardActive) {
    if (mentionCaretState.value.active) mentionCaretState.value = { active: false, query: '', atIndex: 0 }
    return
  }
  const prefix = plainTextBeforeCaret()
  const match = prefix.match(/@([^\s@]*)$/)
  if (!match) {
    if (mentionCaretState.value.active) mentionCaretState.value = { active: false, query: '', atIndex: 0 }
    return
  }
  const query = match[1]
  const previous = mentionCaretState.value
  const changed = !previous.active || previous.query !== query
  mentionCaretState.value = { active: true, query, atIndex: prefix.length - match[0].length }
  if (!previous.active) {
    // 新开一次 @：分类/搜索/分页回到默认，避免沿用上一次弹框的筛选状态。
    mentionTypeFilter.value = 'all'
    mentionPanelSearch.value = ''
    mentionPage.value = 1
  }
  if (changed) emit('searchMentionResources', { query: query.trim(), trigger: '@' })
}

function renderEditorDom() {
  const el = editorEl.value
  if (!el) return
  el.innerHTML = buildEditorHtml(editorText.value)
}

function focusEditorEnd() {
  const el = editorEl.value
  if (!el) return
  el.focus()
  const range = document.createRange()
  range.selectNodeContents(el)
  range.collapse(false)
  const selection = window.getSelection()
  selection?.removeAllRanges()
  selection?.addRange(range)
}

function setEditorContent(text: string) {
  editorText.value = text
  emit('update:modelValue', text)
  renderEditorDom()
  nextTick(() => focusEditorEnd())
}

function syncContextRefsFromText(text: string) {
  const present = new Set<string>()
  for (const ref of contextRefs.value) {
    const label = String(ref.label || ref.title || ref.id || '')
    if (label && text.includes(`@${label}`)) present.add(label)
  }
  for (const ref of contextRefs.value) {
    const label = String(ref.label || ref.title || ref.id || '')
    if (!label || present.has(label)) continue
    emit('removeContextRef', contextRefKey(ref))
  }
}

function afterTextChange(text: string) {
  if (!/(?:^|\s)\/([^\s/]*)$/.test(text || '')) slashPanelDismissed.value = false
  syncMentionFromCaret()
  syncContextRefsFromText(text)
}

function handleEditorInput() {
  const text = editorPlainText()
  editorText.value = text
  emit('update:modelValue', text)
  // 继续输入即视为重新打开 @ 弹框（Escape 关掉后还能继续打）
  mentionPanelDismissed.value = false
  afterTextChange(text)
}

function handleEditorKeydown(event: KeyboardEvent) {
  if (event.isComposing) return
  if (event.key === 'Enter') {
    if (event.shiftKey) {
      event.preventDefault()
      document.execCommand('insertLineBreak')
      return
    }
    event.preventDefault()
    handleSend()
    return
  }
  if (event.key === 'Escape') {
    hideSlashSuggestions()
    // 用户 2026-10-19：Escape 同时收起 @ 引用弹框；继续输入会重新打开（见 handleEditorInput）。
    mentionPanelDismissed.value = true
  }
}

function handleSlashCommand(command: { prompt: string }) {
  slashPanelDismissed.value = true
  emit('draftPrefilled')
  setEditorContent(command.prompt)
}

function hideSlashSuggestions() {
  slashPanelDismissed.value = true
}

async function selectMentionResource(resource: any) {
  emit('addContextRef', resource)
  const label = resource.label || resource.title || resource.id
  const mentionRange = caretRangeForMention()
  if (mentionRange) {
    // 用户 2026-10-19：按**光标位置**替换（支持在文本中间插 @）：只删光标前这段 `@query`，
    // 光标后的正文原样保留；重渲染后把光标放回插入的引用之后，而不是跳到全文末尾。
    const prefix = plainTextBeforeCaret()
    const match = prefix.match(/@([^\s@]*)$/)
    const inserted = `@${label} `
    const caretOffset = (match ? prefix.length - match[0].length : prefix.length) + inserted.length
    mentionRange.deleteContents()
    const textNode = document.createTextNode(inserted)
    mentionRange.insertNode(textNode)
    const selection = window.getSelection()
    if (selection) {
      const afterNode = document.createRange()
      afterNode.setStartAfter(textNode)
      afterNode.collapse(true)
      selection.removeAllRanges()
      selection.addRange(afterNode)
    }
    const replaced = editorPlainText()
    editorText.value = replaced
    emit('update:modelValue', replaced)
    mentionCaretState.value = { active: false, query: '', atIndex: 0 }
    // 等 contextRefs 通过父组件链回传后再渲染，芯片才能命中新引用。
    await nextTick()
    renderEditorDom()
    setCaretByPlainTextOffset(caretOffset)
    return
  }
  // 兜底：光标不在文本节点上（例如刚聚焦、选区在块边缘）时，仍按"整段文本末尾"替换。
  const replaced = editorText.value.replace(/@([^\s@]*)$/, `@${label} `)
  editorText.value = replaced
  emit('update:modelValue', replaced)
  mentionCaretState.value = { active: false, query: '', atIndex: 0 }
  await nextTick()
  renderEditorDom()
  focusEditorEnd()
}

function handleInputFocus() {
  // 输入态不再驱动任何高亮样式（用户 2026-09-25）；保留钩子以便后续需要时接入。
}

function handleInputBlur() {
}

function startMention() {
  const el = editorEl.value
  if (!el) return
  mentionPanelDismissed.value = false
  el.focus()
  document.execCommand('insertText', false, '@')
  const text = editorPlainText()
  editorText.value = text
  emit('update:modelValue', text)
  afterTextChange(text)
}

/** 技能快捷选择（用户 2026-09-25）：下拉列表直接选，不再弹 Skill 目录弹框。
 *  数据复用父组件已经提供的 @ 引用建议（其中 type='skill' 的那部分），不新增接口。 */
const skillMenuOpen = ref(false)
const skillQuery = ref('')
const skillOptions = computed(() => mentionResourceSuggestions.value
  .filter((resource: any) => String(resource?.type || '') === 'skill')
  .map((resource: any) => ({
    id: String(resource.id ?? resource.key ?? resource.label ?? ''),
    label: resource.label || resource.title || String(resource.id ?? ''),
    subtitle: String(resource.subtitle || resource.description || '').trim(),
    raw: resource,
  }))
  .filter((option: any) => option.id))
/** 面板内搜索：按名称/描述过滤（用户 2026-09-25）。 */
const filteredSkillOptions = computed(() => {
  const query = skillQuery.value.trim().toLowerCase()
  if (!query) return skillOptions.value
  return skillOptions.value.filter(option => `${option.label} ${option.subtitle}`.toLowerCase().includes(query))
})

function openSkillMenu() {
  skillMenuOpen.value = true
  // 空查询＝要全量：父组件据此拉一次项目资源建议（含 skill），随后本地按 type 过滤。
  if (!skillOptions.value.length) {
    emit('searchMentionResources', { query: '', trigger: 'skill' })
  }
}

function selectSkillOption(option: { raw: any }) {
  skillMenuOpen.value = false
  skillQuery.value = ''
  selectSkillRef(option.raw)
}

/** 面板底部的「管理技能 / 上传」：交给宿主打开既有 Skill 目录弹框。 */
function openSkillCatalogFromMenu() {
  skillMenuOpen.value = false
  skillQuery.value = ''
  emit('openSkillCatalog')
}

function selectSkillRef(resource: any) {
  emit('addContextRef', resource)
  const label = resource.label || resource.title || resource.id
  const base = editorText.value
  const next = `${base}${base && !/\s$/.test(base) ? ' ' : ''}@${label} `
  editorText.value = next
  emit('update:modelValue', next)
  void nextTick(() => {
    renderEditorDom()
    focusEditorEnd()
  })
}

function handleSend() {
  if (!canSend.value) return
  if (props.loading) emit('queue')
  else emit('send')
}

function openFilePicker() {
  fileInputEl.value?.click()
}

function handleFileChange(event: Event) {
  const target = event.target as HTMLInputElement
  const files = Array.from(target.files || [])
  if (files.length) emit('uploadFiles', files)
  target.value = ''
}

function handlePaste(event: ClipboardEvent) {
  const files = collectClipboardFiles(event.clipboardData)
  if (files.length) emit('uploadFiles', files)
  const text = event.clipboardData?.getData('text/plain') || ''
  if (text) {
    event.preventDefault()
    document.execCommand('insertText', false, text)
  } else if (files.length) {
    event.preventDefault()
  }
}

function handleDrop(event: DragEvent) {
  isDragging.value = false
  const files = Array.from(event.dataTransfer?.files || [])
  if (files.length) emit('uploadFiles', files)
}

function collectClipboardFiles(data: DataTransfer | null) {
  if (!data) return []
  const files = Array.from(data.files || [])
  const fileKeys = new Set(files.map(file => `${file.name}:${file.size}:${file.type}`))
  for (const item of Array.from(data.items || [])) {
    if (item.kind !== 'file') continue
    const file = item.getAsFile()
    if (!file) continue
    const key = `${file.name}:${file.size}:${file.type}`
    if (fileKeys.has(key)) continue
    fileKeys.add(key)
    files.push(file)
  }
  return files
}

function uploadStateText(item: any) {
  if (item.uploadStatus === 'failed') return item.error || i18nT('上传失败')
  if (item.uploadStatus === 'uploading') return `${item.progress || 0}%`
  if (item.parseStatus === 'context_ready') return i18nT('已加入上下文')
  return i18nT('待发送')
}

onMounted(() => {
  editorText.value = props.modelValue || ''
  renderEditorDom()
})

watch(() => props.loading, (v) => {
  if (!v) nextTick(() => editorEl.value?.focus())
})
watch(() => props.modelValue, (value) => {
  // 输入产生的变更已在 handleEditorInput 内处理，这里只响应外部回填/清空。
  if (value === editorText.value) return
  editorText.value = value
  renderEditorDom()
  nextTick(() => focusEditorEnd())
  afterTextChange(editorText.value)
})
</script>

<style scoped>
.composer-shell {
  background: #fff;
  transition: background-color 0.16s ease;
  /* 这里**不加左右内边距**（用户 2026-09-28 第二次反馈「输入框被改窄」）。
     左右留白由所属容器 `.chat-footer` 单点负责（侧栏形态 30px、主壳形态 --chat-gutter），
     容器再用「max-width = 内容列宽 + 两侧留白」把内缘压到信息流列的边界上。
     本组件若自己再加一层 padding，就是在容器的留白之上再缩一圈：
     真机实测（中栏 938px）信息流列 876px，而输入卡只有 844px，左右各错 16px。
     要调宽度请改 `.chat-footer`，不要在这里加 padding。 */
  padding: 0;
}

/* 输入卡片（对齐 deepseek-harness 的 InputBar）：上＝纯输入框，下＝快捷按钮行 + 发送。
   卡片与底部不再有额外留白，贴紧会话区底部。 */
.composer {
  position: relative;
  display: flex;
  flex-direction: column;
  gap: 8px;
  padding: 8px 0 4px;
  border: 1px solid #e6ebf3;
  border-radius: 22px;
  background: #fff;
  /* 阴影保持在容器内边距以内（容器是 overflow:hidden 的裁剪盒，
     阴影比留白大就会在下边缘被切掉）。
     投影收小（用户 2026-09-25：输入框要更贴底，底部留白 28px → 12px）：
     0 6px 18px → 0 4px 10px -2px，向下只溢出约 2px，12px 留白足够放下。 */
  box-shadow: 0 4px 10px -2px rgba(15, 23, 42, 0.08);
  transition: border-color 0.16s ease, background-color 0.16s ease, box-shadow 0.16s ease;
}

/* 底行：左＝上传 / 技能 / 引用资源，右＝发送 */
.composer-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 6px 12px;
  padding: 2px 8px 2px 10px;
  min-width: 0;
}

.composer-row-tools {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
  min-width: 0;
}

.c-tool {
  height: 28px;
  min-height: 28px;
  border-radius: 8px;
  border: 1px solid transparent;
  background: transparent;
  color: #64748b;
  cursor: pointer;
}
.c-tool:hover:not(:disabled) { background: #f1f5f9; color: #334155; }

/* 添加（上传文件）按钮：28px 圆形（DSH 的 + 控制），**与技能/引用资源同高**。
   必须写成 `.c-btn.c-add`：`.c-btn` 的固定 34×34 在本文件里是后声明的同优先级规则，
   单类选择器（`.c-add`）会被它盖掉——此前真机量到 + 是 34×34、比两个 28px 胶囊高一头
   （用户 2026-10-08 要求对齐；同一坑见 `.c-btn.c-chip`）。 */
.c-btn.c-add {
  width: 28px;
  height: 28px;
  min-height: 28px;
  padding: 0;
  border-radius: 999px;
  background: #f1f5f9;
  color: #334155;
}
.c-add:hover:not(:disabled) { background: #e2e8f0; }

/* 技能 / 引用资源：chip 形态（28px 高、左右半圆的胶囊、无边框）。
   必须显式覆盖 .c-btn 的固定 34×34（它是后声明的同优先级规则），
   否则文字会被压在 34px 宽的盒子里、与图标重叠。 */
.c-btn.c-chip {
  width: auto;
  min-width: 0;
  height: 28px;
  border-radius: 999px;
  display: inline-flex;
  align-items: center;
  gap: 4px;
  padding: 0 11px;
  font-size: 13px;
  font-weight: 500;
}
.c-chip-label { white-space: nowrap; }
.c-chip-at { font-weight: 700; color: #4f46e5; }
.c-tool-icon { width: 15px; height: 15px; flex: 0 0 auto; }
.c-chip-chevron { width: 12px; height: 12px; flex: 0 0 auto; opacity: 0.75; }

/* 技能快选面板（用户 2026-09-25）：搜索 + 限高滚动列表 + 底部管理入口 */
.skill-menu {
  width: 260px;
  display: flex;
  flex-direction: column;
  padding: 6px;
  border: 1px solid #e5e7eb;
  border-radius: 10px;
  background: #fff;
  box-shadow: 0 12px 28px rgba(15, 23, 42, 0.12);
}
.skill-menu-search-wrap { padding: 2px 2px 6px; }
.skill-menu-search {
  width: 100%;
  box-sizing: border-box;
  height: 28px;
  padding: 0 8px;
  border: 1px solid #e5e7eb;
  border-radius: 7px;
  background: #fff;
  color: #334155;
  font-size: 12px;
  outline: none;
}
.skill-menu-search:focus { border-color: #c7d2fe; }
.skill-menu-list {
  /* 限高内滚动 */
  max-height: 240px;
  overflow-y: auto;
  padding: 2px;
  scrollbar-width: thin;
}
.skill-menu-item {
  width: 100%;
  display: flex;
  flex-direction: column;
  gap: 1px;
  padding: 6px 8px;
  border: 0;
  border-radius: 7px;
  background: transparent;
  color: #334155;
  text-align: left;
  cursor: pointer;
}
.skill-menu-item:hover { background: #eef2ff; color: #4338ca; }
.skill-menu-item-label { font-size: 13px; }
.skill-menu-item-desc {
  overflow: hidden;
  color: #94a3b8;
  font-size: 11px;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.skill-menu-empty { margin: 6px 8px; color: #94a3b8; font-size: 12px; }
.skill-menu-footer {
  margin-top: 4px;
  padding-top: 6px;
  border-top: 1px solid #f1f5f9;
}
.skill-menu-manage {
  width: 100%;
  height: 28px;
  border: 1px solid #e5e7eb;
  border-radius: 7px;
  background: #fff;
  color: #4f46e5;
  font-size: 12px;
  cursor: pointer;
}
.skill-menu-manage:hover { background: #eef2ff; border-color: #c7d2fe; }


/* 拖入文件时仍有反馈（这是"可放置"提示，不是输入态） */
.composer-shell.is-dragging .composer {
  border-color: rgba(79, 70, 229, 0.58);
  background: #f8faff;
  box-shadow: 0 0 0 3px rgba(79, 70, 229, 0.1), 0 10px 24px rgba(15, 23, 42, 0.08);
}

/* 输入态不再高亮（用户 2026-09-25）：聚焦/输入/自动填充都不加彩色描边与光晕，
   卡片始终是同一副样子，状态只体现在内容上。 */

.composer-input-wrap { position: relative; flex: 1; min-width: 0; display: flex; padding: 2px 10px 0; }
/* 模型入口（DSH 式）已抽成 ComposerModelChip.vue（2026-10-08）：它自己带会话级
   切换逻辑与样式，宿主这里不再留 `.composer-model-chip` 规则（避免两处样式打架）。 */
.send-action-wrap {
  position: relative;
  flex: 0 0 auto;
  min-width: 34px;
  min-height: 34px;
  display: flex;
  align-items: center;
  justify-content: flex-end;
}
/* 方形的图标按钮（发送 / 停止）＝正圆（用户 2026-09-25：都要纯圆或纯圆角）。
   用 999px 而不是 50%：同一个类也服务 auto 宽度的胶囊，999px 两种形态都正确。 */
.c-btn { width: 34px; height: 34px; border: 1px solid #e8e8e8; border-radius: 999px; background: #fff; cursor: pointer; display: flex; align-items: center; justify-content: center; flex-shrink: 0; transition: all 0.15s; }
.c-btn:hover { background: #f5f5f5; border-color: #d0d0d0; }
.c-btn:disabled { opacity: 0.35; cursor: not-allowed; }
.c-send { background: var(--color-accent); border-color: var(--color-accent); color: #fff; }
.c-send:hover { background: #4096ff; }
.c-stop {
  background: rgba(254, 242, 242, 0.82);
  border-color: rgba(248, 113, 113, 0.26);
  color: #dc2626;
  box-shadow: inset 0 0 0 1px rgba(255, 255, 255, 0.68);
}
.c-stop:hover {
  background: #fff1f2;
  border-color: rgba(239, 68, 68, 0.42);
  color: #b91c1c;
}
.c-stop-icon {
  width: 9px;
  height: 9px;
  border-radius: 2.5px;
  background: currentColor;
  box-shadow: 0 0 0 4px rgba(220, 38, 38, 0.08);
}
.c-icon { width: 16px; height: 16px; }
.file-input { display: none; }
.c-input { width: 100%; flex: 1; min-height: calc(1.5em * 3 + 16px); border: 0; border-radius: 0; padding: 8px 12px; background: transparent; font-size: 14px; outline: none; max-height: 320px; line-height: 1.5; font-family: inherit; box-shadow: none; }
.c-input:focus { border-color: transparent; box-shadow: none; }
.c-input-editor {
  color: #0f172a;
  caret-color: #0f172a;
  white-space: pre-wrap;
  word-break: break-word;
  overflow-y: auto;
}
.editor-placeholder {
  position: absolute;
  /* 用 left/right 双侧定位代替 max-width：宽度随输入区自适应，
     长提示词走省略号收尾（用户 2026-09-25：此前 nowrap+overflow:hidden 没有 ellipsis，
     文本被硬切掉、看起来"被遮挡"）。 */
  left: 12px;
  right: 12px;
  top: 8px;
  color: #9ca3af;
  font-size: 14px;
  line-height: 1.5;
  pointer-events: none;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}
.upload-strip {
  display: flex;
  flex-direction: column;
  gap: 6px;
  padding: 0 14px 10px;
  background: transparent;
}

/* 顶部汇总行：总数 + 上传中/失败标签 + 批量移除（不用左侧竖条） */
.upload-strip-head {
  display: flex;
  align-items: center;
  gap: 8px;
  color: #64748b;
  font-size: 12px;
  line-height: 18px;
}

.upload-strip-total { font-weight: 600; color: #475569; }

.upload-strip-tag {
  padding: 1px 7px;
  border-radius: 8px;
  background: #f1f5f9;
  font-size: 11px;
}
.upload-strip-tag.is-uploading { background: #eff6ff; color: #1d4ed8; }
.upload-strip-tag.is-failed { background: #fef2f2; color: #b91c1c; }

.upload-strip-spacer { flex: 1; }

.upload-strip-clear {
  border: 1px solid #e2e8f0;
  border-radius: 8px;
  padding: 2px 9px;
  background: #fff;
  color: #64748b;
  font-size: 11.5px;
  cursor: pointer;
  transition: border-color .14s ease, color .14s ease, background-color .14s ease;
}
.upload-strip-clear:hover { border-color: #fecaca; color: #b91c1c; background: #fff7f6; }

/* chip 容器：数量多时限高可滚（约 3 行），其余靠滚动查看 */
.upload-strip-body {
  display: flex;
  flex-wrap: wrap;
  gap: 7px;
}

.upload-strip-body.is-capped {
  max-height: 104px;
  overflow-y: auto;
  overscroll-behavior: contain;
  padding-right: 2px;
}
.upload-chip {
  max-width: min(360px, 100%);
  min-width: 0;
  height: 30px;
  display: inline-flex;
  align-items: center;
  gap: 7px;
  border: 1px solid rgba(199, 210, 254, 0.72);
  border-radius: 9px;
  padding: 0 7px 0 8px;
  background: linear-gradient(180deg, rgba(255, 255, 255, 0.96), rgba(248, 250, 255, 0.92));
  color: #334155;
  font-size: 12px;
  line-height: 1;
  box-shadow: 0 6px 14px rgba(79, 70, 229, 0.06);
}
.upload-chip.uploading { border-color: #91caff; color: #0958d9; background: #f0f7ff; }
.upload-chip.failed { border-color: #ffa39e; color: #cf1322; background: #fff7f6; }
.upload-name {
  min-width: 0;
  max-width: 220px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  color: #334155;
}
.upload-state {
  flex: 0 0 auto;
  color: #94a3b8;
  white-space: nowrap;
}
.upload-remove {
  width: 19px;
  height: 19px;
  display: grid;
  place-items: center;
  flex: 0 0 auto;
  border: 0;
  border-radius: 7px;
  background: rgba(100, 116, 139, 0.08);
  color: #64748b;
  cursor: pointer;
  font-size: 15px;
  line-height: 1;
  padding: 0;
  transition: background-color .16s ease, color .16s ease;
}
.upload-remove:hover {
  background: rgba(79, 70, 229, 0.12);
  color: #4f46e5;
}
.context-ref-strip {
  display: flex;
  flex-wrap: wrap;
  gap: 7px;
  padding: 10px 14px 10px;
  background: transparent;
}
.context-ref-chip {
  max-width: min(380px, 100%);
  height: 30px;
  display: inline-flex;
  align-items: center;
  gap: 7px;
  border: 1px solid rgba(148, 163, 184, 0.32);
  border-radius: 9px;
  padding: 0 7px 0 8px;
  background: rgba(248, 250, 252, 0.92);
  color: #334155;
  font-size: 12px;
  line-height: 1;
}
.context-ref-kind {
  flex: 0 0 auto;
  color: #64748b;
  font-weight: 700;
}
.context-ref-name {
  min-width: 0;
  max-width: 230px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.context-ref-remove {
  width: 19px;
  height: 19px;
  display: grid;
  place-items: center;
  flex: 0 0 auto;
  border: 0;
  border-radius: 7px;
  background: rgba(100, 116, 139, 0.08);
  color: #64748b;
  cursor: pointer;
  font-size: 15px;
  line-height: 1;
  padding: 0;
}
.context-ref-remove:hover {
  background: rgba(79, 70, 229, 0.12);
  color: #4f46e5;
}
.slash-suggestion-panel {
  position: absolute;
  left: 0;
  right: 0;
  bottom: calc(100% + 8px);
  z-index: 12;
  display: grid;
  gap: 4px;
  max-height: 268px;
  overflow-y: auto;
  padding: 6px;
  border: 1px solid rgba(214, 222, 235, 0.95);
  border-radius: 10px;
  background: rgba(255, 255, 255, 0.98);
  box-shadow: 0 16px 34px rgba(15, 23, 42, 0.13);
}
.slash-command-item {
  min-width: 0;
  display: grid;
  grid-template-columns: minmax(92px, auto) minmax(0, 1fr);
  align-items: center;
  gap: 10px;
  border: 0;
  border-radius: 8px;
  background: transparent;
  color: #334155;
  cursor: pointer;
  font: inherit;
  padding: 7px 9px;
  text-align: left;
}
.slash-command-item:hover {
  background: #f1f5ff;
  color: #4338ca;
}
.slash-command-name {
  color: #1e293b;
  font-size: 13px;
  font-weight: 700;
  white-space: nowrap;
}
.slash-command-desc {
  min-width: 0;
  color: #64748b;
  font-size: 12px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.mention-suggestion-panel {
  position: absolute;
  left: 0;
  right: 0;
  bottom: calc(100% + 8px);
  z-index: 20;
  display: flex;
  flex-direction: column;
  gap: 6px;
  max-height: 320px;
  overflow-y: auto;
  padding: 7px;
  border: 1px solid rgba(214, 222, 235, 0.95);
  border-radius: 12px;
  background: rgba(255, 255, 255, 0.98);
  box-shadow: 0 18px 42px rgba(15, 23, 42, 0.14);
}
.mention-type-bar {
  display: flex;
  flex-wrap: wrap;
  gap: 4px;
  padding-bottom: 6px;
  border-bottom: 1px solid #eef2f7;
}
.mention-type-chip {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  border: 1px solid #e2e8f0;
  border-radius: 999px;
  background: #f8fafc;
  padding: 2px 9px;
  cursor: pointer;
  font-size: 12px;
  color: #475569;
}
.mention-type-chip:hover { border-color: #c7d2fe; color: var(--color-accent-hover, #4338ca); }
.mention-type-chip.active { background: var(--color-accent-soft, #eef2ff); border-color: var(--color-accent-border, #c7d2fe); color: var(--color-accent-hover, #4338ca); font-weight: 600; }
.mention-type-count { font-size: 11px; color: #94a3b8; }
.mention-group { display: grid; gap: 2px; }
.mention-group-title {
  padding: 3px 9px 1px;
  color: #94a3b8;
  font-size: 11px;
  font-weight: 600;
  position: sticky;
  top: -7px;
  background: rgba(255, 255, 255, 0.98);
  z-index: 1;
}
.mention-resource-item {
  display: grid;
  gap: 3px;
  width: 100%;
  border: 0;
  border-radius: 9px;
  padding: 8px 9px;
  background: transparent;
  color: #1e293b;
  text-align: left;
  cursor: pointer;
}
.mention-resource-item:hover {
  background: rgba(79, 70, 229, 0.08);
}
.mention-resource-main {
  display: flex;
  align-items: center;
  gap: 8px;
  min-width: 0;
}
.mention-resource-kind {
  flex: 0 0 auto;
  min-width: 56px;
  color: #64748b;
  font-size: 12px;
  font-weight: 700;
}
.mention-resource-title {
  min-width: 0;
  overflow: hidden;
  color: #172033;
  font-size: 13px;
  font-weight: 700;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.mention-resource-desc,
.mention-empty {
  color: #64748b;
  font-size: 12px;
  line-height: 18px;
}
.mention-empty {
  padding: 8px 9px;
}
</style>

<style>
/* 内容可编辑区通过 innerHTML 动态插入的 @引用 芯片，scoped 样式无法命中，需全局声明。 */
.c-input-editor .inline-chip {
  display: inline-block;
  background: #eef2ff;
  border: 1px solid #c7d2fe;
  border-radius: 5px;
  padding: 0 5px;
  margin: 0 2px;
  color: #3730a3;
  font-size: 13px;
  line-height: 1.4;
  white-space: nowrap;
  vertical-align: baseline;
}
</style>





<style scoped>
/* 用户 2026-09-30：引用资源弹框 —— 分类 TAB（共享分段组件）与搜索框同排；底部分页右对齐。 */
.mention-toolbar {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 8px 10px 6px;
  border-bottom: 1px solid #f1f5f9;
}
.mention-toolbar .mention-search { flex: 1 1 auto; min-width: 0; }
.mention-pager {
  display: flex;
  justify-content: flex-end;
  padding: 8px 10px;
  border-top: 1px solid #f1f5f9;
}
</style>

<style scoped>
/* 用户 2026-09-30（截图反馈重做）：引用资源弹框在窄栏里要"一行工具条 + 单行列表"。
   —— 分类用紧凑下拉（不再撑满/断行），搜索框同排占满剩余宽度。 */
.mention-toolbar {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 8px 10px 6px;
  border-bottom: 1px solid #f1f5f9;
}
.mention-toolbar .mention-type-select { flex: 0 0 auto; min-width: 132px; max-width: 168px; }
.mention-toolbar .mention-search { flex: 1 1 auto; min-width: 0; }
/* 列表：受控高度 + 内部滚动，保证底部分页器始终可见 */
.mention-list {
  max-height: 320px;
  overflow-y: auto;
  padding: 4px 0;
}
.mention-resource-item {
  display: flex;
  align-items: center;
  gap: 8px;
  width: 100%;
  min-width: 0;
  padding: 7px 10px;
  border: 0;
  background: transparent;
  text-align: left;
  cursor: pointer;
}
.mention-resource-item:hover { background: #f8fafc; }
.mention-resource-title {
  flex: 0 0 auto;
  max-width: 46%;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  font-size: 13px;
  color: #0f172a;
}
.mention-resource-desc {
  flex: 1 1 auto;
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  font-size: 12px;
  color: #94a3b8;
}
.mention-resource-type {
  flex: 0 0 auto;
  font-size: 11px;
  color: #64748b;
  background: #f1f5f9;
  border-radius: 5px;
  padding: 1px 6px;
  white-space: nowrap;
}
</style>


<style scoped>
/* 用户 2026-09-30：类型标签被压成「Skil…」——它必须保持完整宽度，压缩只发生在中间那段描述上。 */
.mention-resource-type {
  flex: 0 0 auto;
  min-width: 46px;
  text-align: center;
  overflow: visible;
  text-overflow: clip;
}
</style>

<style scoped>
/* 用户 2026-10-09：**AI 输入区按钮统一灰色系**（发送/停止按钮保持原色不动）。
   实测差异：添加=浅灰底/技能·引用=白底/模型=透明无边框且只有 22px 高，文字灰有三套。
   统一 token：底 #f1f5f9、边框 1px #e2e8f0、文字/图标 #475569、hover 底 #e2e8f0、圆角 999px、**高度一律 28px**。 */
.composer-row-tools .c-tool,
.composer-row-tools .c-tool.c-add,
.composer-row-tools .c-tool.c-chip {
  height: 28px;
  min-height: 28px;
  padding: 0 10px;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  gap: 4px;
  background: #f1f5f9;
  border: 1px solid #e2e8f0;
  border-radius: 999px;
  color: #475569;
  font-size: 12.5px;
  font-weight: 500;
  box-shadow: none;
  transition: background-color .14s ease, border-color .14s ease, color .14s ease;
}
.composer-row-tools .c-tool.c-add {
  width: 28px;
  padding: 0;
}
.composer-row-tools .c-tool:hover,
.composer-row-tools .c-tool.c-chip:hover {
  background: #e2e8f0;
  border-color: #cbd5e1;
  color: #334155;
}
/* 技能/引用里的图标、@ 符号、箭头与文字同色，保持一整套灰。 */
.composer-row-tools .c-tool .c-tool-icon,
.composer-row-tools .c-tool .c-chip-at,
.composer-row-tools .c-tool .c-chip-chevron,
.composer-row-tools .c-tool .c-chip-label {
  color: inherit;
}
/* 发送 / 停止按钮：**保持现有色系**，只保证与左排等高。 */
.composer-row-tools .c-btn.c-send,
.composer-row-tools .c-btn.c-stop {
  height: 28px;
  min-height: 28px;
}
</style>

<style scoped>
/* 用户 2026-10-09（第二轮）：
   ① 发送区与**模型下拉**之间要有左边距（原来贴在一起）；
   ② 底部这排**灰色再浅一档**：底 #f1f5f9 → **#f8fafc**、边 #e2e8f0 → **#eef2f7**、
      文字 #475569 → **#64748b**；hover 底 **#f1f5f9** / 边 **#e2e8f0**（比原来浅）。 */
.composer-row-tools .c-tool,
.composer-row-tools .c-tool.c-add,
.composer-row-tools .c-tool.c-chip {
  background: #f8fafc;
  border-color: #eef2f7;
  color: #64748b;
}
.composer-row-tools .c-tool:hover,
.composer-row-tools .c-tool.c-chip:hover {
  background: #f1f5f9;
  border-color: #e2e8f0;
  color: #475569;
}
/* 发送/停止与前面的模型下拉之间留出左边距（用户 2026-10-09）。 */
.composer-row-tools .send-action-wrap {
  margin-left: 8px;
}
</style>

<style scoped>
/* 用户 2026-10-09（修正）：`.send-action-wrap` 与 `.composer-row-tools` 是**兄弟**，
   上一版写成后代选择器（.composer-row-tools .send-action-wrap）所以没命中。
   这里用正确的选择器给发送区加左边距（实测之前 gapModelToSend = 0）。 */
.send-action-wrap {
  margin-left: 8px;
}
</style>

<style scoped>
/* 用户 2026-10-09（定位修正）：`.send-action-wrap` 是 **flex 行、包住「模型 + 发送」**（实测 wrap.left 671
   = 模型 left 671），所以给 wrap 加 margin 只会把整组右移，起不到"发送与模型之间"的作用。
   真正的间距应加在**发送按钮自身**上；wrap 的 margin 撤回。 */
.send-action-wrap {
  margin-inline-start: auto;
  max-width: 100%;
  flex-wrap: wrap;
  justify-content: flex-end;
}
.send-action-wrap .c-send,
.send-action-wrap .c-stop {
  margin-left: 8px;
}
</style>

.c-btn.c-platform {
  height: 28px;
  padding: 0 10px;
  border-radius: 14px;
  font-size: 12px;
  color: #1d4ed8;
  background: #eff6ff;
  border: 1px solid #bfdbfe;
}

.c-btn.c-platform:hover {
  background: #dbeafe;
}

<script setup>
import { computed, nextTick, onMounted, onUnmounted, reactive, ref, watch } from 'vue'
import { useRoute } from 'vue-router'
import { message } from 'ant-design-vue'
import api from '@/api'
import { marked } from 'marked'
import { markedHighlight } from 'marked-highlight'
import mermaid from 'mermaid'
import hljs from 'highlight.js'
import { versionLogs } from '@/content/version-log'
import { gettingStartedDocs } from '@/content/getting-started'
import 'highlight.js/styles/github.css'
import { t } from '@/i18n'

/**
 * 帮助中心（项目右栏标签 `user.help`）。
 *
 * 用户 2026-11-26：
 *   ① 左右两侧**只是目录**，不是菜单 —— 左侧「文档目录」去掉了树形连线/文件夹图标/行内胶囊，
 *      改成"分组标题 + 条目"的书的目录样式；右侧「本页目录」改成带发丝线书脊的大纲，
 *      选中态用**短竖线标记**而不是菜单式底色块。
 *   ② 修「第一次打开帮助中心会自动关闭」：原实现把选中的文档以 `?doc=` 写回全局 query，
 *      用的是打开瞬间那份**旧 query**，会把布局刚写进去的 `panel=user.help&open=…` 顶掉；
 *      布局侧再按 URL 重建标签集，帮助中心标签就被清掉了。
 *      现在**选中项不进 URL**（面板内部选中态本就不该进 URL，见方案 §10.7），
 *      改为记在 localStorage，重开回到上次那篇；`?doc=` 仍作为深链接入参读取。
 */
const route = useRoute()
const props = defineProps({ docRequest: { type: Object, default: null } })
const emit = defineEmits(['doc-request-handled'])

// ---------- 状态 ----------
const serverTree = ref([])
const tree = computed(() => [
  {
    key: 'getting-started',
    title: t('新手指南'),
    type: 'directory',
    children: gettingStartedDocs.map(doc => ({ ...doc, key: doc.path, title: t(doc.title), type: 'file' })),
  },
  buildVersionLogTreeNode(),
  ...serverTree.value,
])
let docRenderRun = 0
const selectedKey = ref(null)
const docContent = ref('')
const docTitle = ref('')
const guidePageUrl = ref('')
const docDate = ref('')
const loadingTree = ref(false)
const loadingContent = ref(false)
const searchKeyword = ref('')
// 分组折叠状态：默认全开，只记录"被关掉的分组"
const closedSections = reactive({})

// 版本更新日志：作为目录里的一个顶层分组（与「系统说明」等目录同级），各版本是其条目。
// 内容随前端 bundle 分发（versionLogs），不请求后端 help-docs。
const VERSION_LOG_DIR_KEY = '__version_log__'
const LAST_DOC_STORAGE_KEY = 'datagov_help_last_doc'

function buildVersionLogTreeNode() {
  return {
    key: VERSION_LOG_DIR_KEY,
    title: t('版本更新日志'),
    type: 'directory',
    children: versionLogs.map((item) => ({
      key: `${VERSION_LOG_DIR_KEY}/${item.version}`,
      title: item.version,
      type: 'file',
      version: item.version,
      date: item.date || '',
      path: `${VERSION_LOG_DIR_KEY}:${item.version}`,
    })),
  }
}

// TOC
const tocItems = ref([])
const activeTocId = ref('')
const contentRef = ref(null)
const scrollAreaRef = ref(null)

// 缓存渲染后的 HTML（含 mermaid SVG），避免 Vue 重渲染时覆盖已渲染的 SVG
const renderedHtml = ref('')

// ---------- 自适应：视口宽 ≠ 面板宽，这里按**容器**宽度决定两侧目录的去留 ----------
const rootRef = ref(null)
const rootWidth = ref(0)
let resizeObserver = null
/** 面板窄到放不下三栏时收起右侧大纲（它只是同一篇文档的目录，优先级低于正文）。 */
const tocHiddenByWidth = computed(() => rootWidth.value > 0 && rootWidth.value < 660)
/** 再窄下去左侧目录也不该挤占正文：默认收起成 44px 竖条，点开则以浮层覆盖正文。 */
const indexForcedCollapsed = computed(() => rootWidth.value > 0 && rootWidth.value < 600)
const sidebarManual = ref(null) // null=跟随宽度；true=用户手动收起；false=用户手动展开
const sidebarCollapsed = computed(() => (
  sidebarManual.value === null ? indexForcedCollapsed.value : sidebarManual.value
))
const indexAsOverlay = computed(() => indexForcedCollapsed.value && !sidebarCollapsed.value)
function toggleSidebar() {
  sidebarManual.value = !sidebarCollapsed.value
}
// 跨过断点（面板被拖宽/拖窄）时，尺寸说了算，清掉上一段宽度留下的手动状态
watch(indexForcedCollapsed, () => { sidebarManual.value = null })
// 右侧大纲的手动收起/展开（默认展开；窄到放不下时整列换成标题旁的「本页目录」浮层）
const tocCollapsed = ref(false)

// 窄栏时的「本页目录」浮层（点击外部/选中即关闭）
const tocPopoverOpen = ref(false)
function toggleTocPopover() {
  tocPopoverOpen.value = !tocPopoverOpen.value
}

// ---------- Mermaid 初始化 ----------
mermaid.initialize({
  startOnLoad: false,
  theme: 'default',
  securityLevel: 'loose',
})

// ---------- Mermaid 代码缓存 ----------
const mermaidCodeMap = new Map()

// ---------- Marked 配置：使用 marked-highlight 官方扩展 ----------
marked.use(
  markedHighlight({
    langPrefix: 'hljs language-',
    highlight(code, lang) {
      if (lang && hljs.getLanguage(lang)) {
        return hljs.highlight(code, { language: lang }).value
      }
      return hljs.highlightAuto(code).value
    },
  })
)

// 预处理：提取 mermaid 代码块，替换为 HTML 占位 div
function preprocessMarkdown(raw) {
  mermaidCodeMap.clear()
  let index = 0
  return raw.replace(
    /```mermaid\s*\n([\s\S]*?)```/g,
    (_, code) => {
      const id = `mermaid-${index++}`
      mermaidCodeMap.set(id, code.trim())
      return `<div class="mermaid-container"><div class="mermaid" id="${id}"></div></div>`
    }
  )
}

// 后处理：给标题加 id 用于 TOC 锚点导航
function addHeadingIds(html) {
  let headingIdx = 0
  return html.replace(/<h([1-4])>(.+?)<\/h\1>/g, (_, level, text) => {
    const id = `heading-${headingIdx++}`
    return `<h${level} id="${id}">${text}</h${level}>`
  })
}

function renderMarkdown(raw) {
  const preprocessed = preprocessMarkdown(raw)
  return addHeadingIds(
    marked.parse(preprocessed, {
      gfm: true,
      breaks: false,
      headerIds: false,
    })
  )
}

// 渲染 Mermaid 图：使用 mermaid.render() 逐个渲染，避免 mermaid.run() 的 DOM 编码问题
// 渲染完成后将含 SVG 的 HTML 写回 renderedHtml，防止 Vue 重渲染时覆盖 SVG
async function renderMermaidElements(run) {
  const codes = new Map(mermaidCodeMap)
  mermaidCodeMap.clear()
  await nextTick()
  if (run !== docRenderRun || !contentRef.value) return
  const elements = contentRef.value.querySelectorAll('.mermaid')
  let rendered = false
  for (const el of elements) {
    const id = el.id
    const code = codes.get(id)
    if (!code) continue
    if (el.getAttribute('data-processed') === 'true') continue
    try {
      if (run !== docRenderRun) return
      const uniqueId = `mermaid-svg-${crypto.randomUUID?.() || Math.random().toString(36).slice(2)}-${id}`
      const { svg } = await mermaid.render(uniqueId, code)
      if (run !== docRenderRun) return
      el.innerHTML = svg
      el.setAttribute('data-processed', 'true')
      rendered = true
    } catch (err) {
      console.warn('Mermaid render error:', err)
    }
  }
  // 将含 SVG 的完整 HTML 写回，防止 Vue v-html 重渲染时覆盖已渲染的 SVG
  if (rendered && run === docRenderRun && contentRef.value) {
    renderedHtml.value = contentRef.value.innerHTML
  }
}

// ---------- TOC 生成 ----------
function buildToc() {
  const container = contentRef.value
  if (!container) {
    tocItems.value = []
    return
  }
  const headings = container.querySelectorAll('h1[id], h2[id], h3[id], h4[id]')
  const items = []
  headings.forEach(h => {
    items.push({
      id: h.id,
      text: h.textContent,
      level: parseInt(h.tagName.charAt(1)),
    })
  })
  // 一级标题就是文档标题本身，不再在大纲里重复一遍
  tocItems.value = items.filter(item => item.level > 1)
}

// ---------- Scroll Spy ----------
let scrollContainer = null
function handleScroll() {
  if (!scrollContainer) return
  const headings = scrollContainer.querySelectorAll('h2[id], h3[id], h4[id]')
  let current = ''
  headings.forEach(h => {
    if (h.getBoundingClientRect().top <= 96) {
      current = h.id
    }
  })
  activeTocId.value = current
}

function scrollToHeading(id) {
  const el = contentRef.value?.querySelector(`#${CSS.escape(id)}`)
  if (el && scrollContainer) {
    scrollContainer.scrollTo({ top: el.offsetTop - 24, behavior: 'smooth' })
  }
  tocPopoverOpen.value = false
}

// ---------- 目录数据 ----------
/** 版本号「v4.4.1.0（简版）」拆成主名 + 小标签，目录里对齐才好读。 */
function decorateFile(node) {
  const raw = String(node.version || node.title || '')
  const matched = raw.match(/^(.*?)[（(]简版[）)]$/)
  const label = (matched ? matched[1] : raw).trim()
  const tag = matched ? t('简版') : ''
  const date = String(node.date || '').slice(5)
  return {
    key: node.key,
    label,
    tag,
    date,
    // 搜索要能命中「简版」这种只在标签里的词，以及原始标题与日期
    searchText: `${label} ${tag} ${raw} ${date}`.toLowerCase(),
    node,
  }
}

function collectFiles(nodes, out = []) {
  for (const node of nodes || []) {
    if (node.type === 'file') out.push(decorateFile(node))
    else if (node.children) collectFiles(node.children, out)
  }
  return out
}

const sections = computed(() => {
  const list = []
  const loose = []
  for (const node of tree.value) {
    if (node.type === 'directory') {
      const items = collectFiles(node.children)
      if (items.length) list.push({ key: node.key, title: node.title, items })
    } else if (node.type === 'file') {
      loose.push(decorateFile(node))
    }
  }
  if (loose.length) list.unshift({ key: '__loose__', title: '', items: loose })
  return list
})

const totalDocs = computed(() => sections.value.reduce((sum, section) => sum + section.items.length, 0))

/** 当前文档所属的分组名（目录里的一级分组）：正文抬头用它当"栏目"，比笼统的「帮助文档」有信息量。 */
const currentSectionTitle = computed(() => (
  sections.value.find(section => section.items.some(item => item.key === selectedKey.value))?.title || ''
))

const keyword = computed(() => searchKeyword.value.trim().toLowerCase())

const visibleSections = computed(() => {
  if (!keyword.value) return sections.value
  return sections.value
    .map(section => ({
      ...section,
      items: section.items.filter(item => item.searchText.includes(keyword.value)),
    }))
    .filter(section => section.items.length)
})

const isSectionOpen = (key) => (keyword.value ? true : closedSections[key] !== true)
function toggleSection(key) {
  if (keyword.value) return
  closedSections[key] = !(closedSections[key] === true)
}
function isSelected(key) {
  return key === selectedKey.value
}

// ---------- 数据加载 ----------
async function loadTree() {
  loadingTree.value = true
  try {
    const res = await api.helpDocs.listHelpDocs()
    serverTree.value = res?.tree || []
  } catch (err) {
    console.error('Failed to load help docs tree:', err)
    message.error(t('加载帮助文档目录失败'))
  } finally {
    loadingTree.value = false
  }
}

function findNodeByPath(nodes, targetPath) {
  for (const node of nodes) {
    if (node.path === targetPath) return node
    if (node.children) {
      const found = findNodeByPath(node.children, targetPath)
      if (found) return found
    }
  }
  return null
}

function readLastDocPath() {
  try {
    return localStorage.getItem(LAST_DOC_STORAGE_KEY) || ''
  } catch {
    return ''
  }
}

function rememberDocPath(path) {
  try {
    if (path) localStorage.setItem(LAST_DOC_STORAGE_KEY, path)
  } catch {
    /* localStorage 不可用时静默降级：只是记不住上次看到哪篇 */
  }
}

async function finishDocRender(run) {
  loadingContent.value = false
  await renderMermaidElements(run)
  await nextTick()
  if (run !== docRenderRun) return
  buildToc()
  // 绑定滚动监听（列容器是滚动宿主）
  scrollContainer = scrollAreaRef.value
  if (scrollContainer) {
    scrollContainer.removeEventListener('scroll', handleScroll)
    scrollContainer.addEventListener('scroll', handleScroll, { passive: true })
    scrollContainer.scrollTo({ top: 0 })
  }
  handleScroll()
}

async function selectDoc(node) {
  if (!node) return
  const run = ++docRenderRun
  selectedKey.value = node.key
  docTitle.value = node.title
  docDate.value = ''
  loadingContent.value = true
  tocItems.value = []
  activeTocId.value = ''
  tocPopoverOpen.value = false
  rememberDocPath(node.path)
  if (indexAsOverlay.value) sidebarManual.value = true

  // 只嵌入随前端交付的静态指南。其目录和滚动由网页自身负责。
  guidePageUrl.value = gettingStartedDocs.find(doc => doc.path === node.path)?.pageUrl || ''
  if (guidePageUrl.value) {
    loadingContent.value = false
    return
  }

  // 版本更新日志节点：内容已随前端 bundle 分发，不请求后端 help-docs/content
  if (node.version) {
    const item = versionLogs.find(v => v.version === node.version) || null
    docContent.value = item?.content || ''
    docTitle.value = item?.title || node.title
    docDate.value = item?.date || ''
    renderedHtml.value = renderMarkdown(docContent.value)
    await finishDocRender(run)
    return
  }

  try {
    const content = await api.helpDocs.getHelpDocContent(node.path)
    if (run !== docRenderRun) return
    docContent.value = typeof content === 'string' ? content : content?.data || ''
    renderedHtml.value = renderMarkdown(docContent.value)
  } catch (err) {
    if (run !== docRenderRun) return
    console.error('Failed to load doc content:', err)
    docContent.value = `> ${t('加载文档内容失败')}`
    renderedHtml.value = renderMarkdown(docContent.value)
  } finally {
    if (run === docRenderRun) await finishDocRender(run)
  }
}

function findFirstFile(nodes) {
  for (const node of nodes) {
    if (node.type === 'file') return node
    if (node.children) {
      const found = findFirstFile(node.children)
      if (found) return found
    }
  }
  return null
}

function openDocByPath(path) {
  if (!path) return false
  const node = findNodeByPath(tree.value, path)
  if (!node) return false
  selectDoc(node)
  return true
}

// ---------- 生命周期 ----------
function handleGlobalPointerDown(event) {
  const target = event.target
  // 窄栏下目录是浮层：点到正文就收回去，避免一直盖着内容
  if (indexAsOverlay.value && !rootRef.value?.querySelector('.docs-index')?.contains(target)) {
    sidebarManual.value = true
  }
  if (!tocPopoverOpen.value) return
  if (rootRef.value?.querySelector('.doc-toc-trigger')?.contains(target)) return
  if (rootRef.value?.querySelector('.toc-popover')?.contains(target)) return
  tocPopoverOpen.value = false
}

function handleGlobalKeydown(event) {
  if (event.key === 'Escape') tocPopoverOpen.value = false
}

// 先量尺寸再拉目录：慢网络下不然会先按"宽屏"画一帧、再跳成窄屏（右侧大纲闪一下才消失）
onMounted(() => {
  if (!rootRef.value) return
  rootWidth.value = rootRef.value.clientWidth || 0
  if (typeof ResizeObserver === 'undefined') return
  resizeObserver = new ResizeObserver((entries) => {
    const width = entries[0]?.contentRect?.width || 0
    if (width) rootWidth.value = width
  })
  resizeObserver.observe(rootRef.value)
})

// 空态发来的文章选择只在面板内消费；后端目录仍加载时也能打开内置指南。
watch(() => props.docRequest, (request) => {
  if (openDocByPath(request?.path)) emit('doc-request-handled')
}, { immediate: true })

onMounted(async () => {
  document.addEventListener('pointerdown', handleGlobalPointerDown, true)
  document.addEventListener('keydown', handleGlobalKeydown)
  await loadTree()
  if (!rootRef.value || selectedKey.value) return
  // 优先级：URL 深链 ?doc= → 上次看的那篇 → 目录第一篇。
  const deepLink = String(route.query?.doc || '')
  if (!openDocByPath(deepLink) && !openDocByPath(readLastDocPath())) {
    const firstFile = findFirstFile(tree.value)
    if (firstFile) selectDoc(firstFile)
  }
})

onUnmounted(() => {
  docRenderRun++
  if (scrollContainer) {
    scrollContainer.removeEventListener('scroll', handleScroll)
  }
  resizeObserver?.disconnect()
  resizeObserver = null
  document.removeEventListener('pointerdown', handleGlobalPointerDown, true)
  document.removeEventListener('keydown', handleGlobalKeydown)
})
</script>

<template>
  <div
    ref="rootRef"
    class="help-docs-viewer"
    :class="{ 'is-compact': rootWidth > 0 && rootWidth < 900 }"
  >
    <!-- 窄栏点开目录时的压暗层：让浮层看起来是"抽屉"，不是内容重叠 -->
    <div
      v-if="indexAsOverlay"
      class="index-scrim"
      @click="sidebarManual = true"
    />

    <!-- 左侧：文档目录（分组 + 条目，不是菜单也不是文件树） -->
    <aside
      class="docs-index"
      :class="{ collapsed: sidebarCollapsed, overlay: indexAsOverlay }"
    >
      <div class="index-head">
        <div
          v-show="!sidebarCollapsed"
          class="index-head-copy"
        >
          <span class="index-eyebrow">{{ $t('文档目录') }}</span>
          <span class="index-count">{{ $t('{0} 篇', [totalDocs]) }}</span>
        </div>
        <button
          class="rail-toggle"
          type="button"
          :title="sidebarCollapsed ? $t('展开文档目录') : $t('收起文档目录')"
          :aria-label="sidebarCollapsed ? $t('展开文档目录') : $t('收起文档目录')"
          @click="toggleSidebar"
        >
          <!-- 用户 2026-11-26：原来借用平台「收起左栏」的侧栏图标，和系统左栏的折叠控件长得一样，
               读起来像同一个开关。这里换成方向箭头：收起朝左、展开朝右。 -->
          <svg
            class="rail-chevron"
            :class="{ flipped: sidebarCollapsed }"
            width="15"
            height="15"
            viewBox="0 0 24 24"
            fill="none"
            stroke="currentColor"
            stroke-width="2"
            stroke-linecap="round"
            stroke-linejoin="round"
          >
            <polyline points="15 5 8 12 15 19" />
          </svg>
        </button>
      </div>

      <div
        v-show="!sidebarCollapsed"
        class="index-body"
      >
        <label class="index-search">
          <svg
            width="13"
            height="13"
            viewBox="0 0 24 24"
            fill="none"
            stroke="currentColor"
            stroke-width="2"
          >
            <circle
              cx="11"
              cy="11"
              r="7"
            />
            <line
              x1="16.5"
              y1="16.5"
              x2="21"
              y2="21"
            />
          </svg>
          <input
            v-model="searchKeyword"
            type="search"
            :placeholder="$t('搜索文档')"
            :aria-label="$t('搜索文档')"
          >
        </label>

        <div
          v-if="loadingTree"
          class="index-empty"
        >
          <a-spin size="small" />
        </div>
        <div
          v-else-if="!totalDocs"
          class="index-empty"
        >
          {{ $t('暂无帮助文档') }}
        </div>
        <div
          v-else-if="!visibleSections.length"
          class="index-empty"
        >
          {{ $t('没有匹配的文档') }}
        </div>

        <template v-else>
          <div
            v-for="section in visibleSections"
            :key="section.key"
            class="index-section"
          >
            <button
              v-if="section.title"
              type="button"
              class="index-section-head"
              @click="toggleSection(section.key)"
            >
              <span class="index-section-title">{{ section.title }}</span>
              <span class="index-section-count">{{ section.items.length }}</span>
              <svg
                class="index-chevron"
                :class="{ closed: !isSectionOpen(section.key) }"
                width="12"
                height="12"
                viewBox="0 0 24 24"
                fill="none"
                stroke="currentColor"
                stroke-width="2"
              >
                <polyline points="6 9 12 15 18 9" />
              </svg>
            </button>
            <ul
              v-show="isSectionOpen(section.key)"
              class="index-list"
            >
              <li
                v-for="item in section.items"
                :key="item.key"
              >
                <button
                  type="button"
                  class="index-item"
                  :class="{ active: isSelected(item.key) }"
                  :title="item.label"
                  @click="selectDoc(item.node)"
                >
                  <span class="index-item-label">{{ item.label }}</span>
                  <span
                    v-if="item.tag"
                    class="index-item-tag"
                  >{{ item.tag }}</span>
                  <span
                    v-if="item.date"
                    class="index-item-date"
                  >{{ item.date }}</span>
                </button>
              </li>
            </ul>
          </div>
        </template>
      </div>
    </aside>

    <!-- 中间：正文 -->
    <main
      ref="scrollAreaRef"
      class="docs-content"
    >
      <div
        v-if="!docTitle"
        class="content-empty"
      >
        <div class="empty-hint">
          <svg
            width="40"
            height="40"
            viewBox="0 0 24 24"
            fill="none"
            stroke="currentColor"
            stroke-width="1.2"
          >
            <path d="M4 19.5A2.5 2.5 0 0 1 6.5 17H20" />
            <path d="M6.5 2H20v20H6.5A2.5 2.5 0 0 1 4 19.5v-15A2.5 2.5 0 0 1 6.5 2z" />
          </svg>
          <p>{{ $t('从左侧目录选择文档查看') }}</p>
        </div>
      </div>

      <div
        v-else-if="loadingContent"
        class="content-empty"
      >
        <div class="empty-hint">
          <a-spin size="small" />
          <p>{{ $t('加载中...') }}</p>
        </div>
      </div>

      <div v-else-if="guidePageUrl" class="guide-webpage">
        <div class="guide-webpage-bar">
          <a :href="guidePageUrl" target="_blank" rel="noopener noreferrer">{{ $t('在新标签页阅读') }} ↗</a>
        </div>
        <iframe
          :key="guidePageUrl"
          :src="guidePageUrl"
          :title="docTitle"
          sandbox="allow-same-origin"
        />
      </div>

      <article
        v-else
        class="doc-body"
      >
        <header class="doc-head">
          <div class="doc-head-main">
            <h2 class="doc-title">
              {{ docTitle }}
            </h2>
            <div class="doc-meta">
              <span
                v-if="currentSectionTitle"
                class="doc-kind"
              >{{ currentSectionTitle }}</span>
              <span
                v-if="currentSectionTitle && docDate"
                class="doc-meta-dot"
              />
              <span v-if="docDate">{{ $t('发布于 \u007b0\u007d', [docDate]) }}</span>
            </div>
          </div>
          <!-- 窄栏下右侧大纲放不下：收到这里，点开是浮层 -->
          <button
            v-if="tocHiddenByWidth && tocItems.length"
            type="button"
            class="doc-toc-trigger"
            :class="{ open: tocPopoverOpen }"
            :aria-expanded="tocPopoverOpen ? 'true' : 'false'"
            @click="toggleTocPopover"
          >
            <svg
              width="13"
              height="13"
              viewBox="0 0 24 24"
              fill="none"
              stroke="currentColor"
              stroke-width="2"
            >
              <line
                x1="4"
                y1="7"
                x2="20"
                y2="7"
              />
              <line
                x1="4"
                y1="12"
                x2="14"
                y2="12"
              />
              <line
                x1="4"
                y1="17"
                x2="17"
                y2="17"
              />
            </svg>
            {{ $t('本页目录') }}
          </button>
          <Transition name="toc-pop">
            <nav
              v-if="tocPopoverOpen && tocHiddenByWidth"
              class="toc-popover"
            >
              <a
                v-for="item in tocItems"
                :key="item.id"
                class="toc-pop-item"
                :class="{ active: item.id === activeTocId, [`toc-level-${item.level}`]: true }"
                @click.prevent="scrollToHeading(item.id)"
              >{{ item.text }}</a>
            </nav>
          </Transition>
        </header>

        <div
          ref="contentRef"
          class="markdown-body"
          v-html="renderedHtml"
        />
      </article>
    </main>

    <!-- 右侧：本页目录（发丝线书脊 + 选中短竖线） -->
    <aside
      v-if="!guidePageUrl && !tocHiddenByWidth"
      class="docs-toc"
      :class="{ collapsed: tocCollapsed }"
    >
      <div class="toc-head">
        <span class="toc-eyebrow">{{ $t('本页目录') }}</span>
        <button
          class="rail-toggle"
          type="button"
          :title="tocCollapsed ? $t('展开章节目录') : $t('收起章节目录')"
          :aria-label="tocCollapsed ? $t('展开章节目录') : $t('收起章节目录')"
          @click="tocCollapsed = !tocCollapsed"
        >
          <svg
            class="rail-chevron"
            :class="{ flipped: !tocCollapsed }"
            width="15"
            height="15"
            viewBox="0 0 24 24"
            fill="none"
            stroke="currentColor"
            stroke-width="2"
            stroke-linecap="round"
            stroke-linejoin="round"
          >
            <polyline points="15 5 8 12 15 19" />
          </svg>
        </button>
      </div>
      <div
        v-show="!tocCollapsed"
        class="toc-body"
      >
        <p
          v-if="!tocItems.length"
          class="toc-empty"
        >
          {{ $t('无章节') }}
        </p>
        <nav
          v-else
          class="toc-nav"
        >
          <a
            v-for="item in tocItems"
            :key="item.id"
            class="toc-link"
            :class="{
              'toc-active': item.id === activeTocId,
              [`toc-level-${item.level}`]: true,
            }"
            :title="item.text"
            @click.prevent="scrollToHeading(item.id)"
          >{{ item.text }}</a>
        </nav>
      </div>
    </aside>
  </div>
</template>

<style scoped>
.help-docs-viewer {
  position: relative;
  display: flex;
  flex: 1 1 auto;
  align-self: stretch;
  min-width: 0;
  min-height: 0;
  height: 100%;
  overflow: hidden;
  background: #fff;
}

/* ---- 左右两侧共用的折叠按钮：只留图标，不画边框（不是菜单项） ---- */
.rail-toggle {
  width: 26px;
  height: 26px;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  flex: 0 0 auto;
  border: 0;
  border-radius: 6px;
  background: transparent;
  color: #9aa4b5;
  cursor: pointer;
  transition: color .15s ease, background-color .15s ease;
}
.rail-toggle:hover {
  background: #f1f4f9;
  color: #475569;
}
.rail-chevron { transition: transform .2s ease; }
.rail-chevron.flipped { transform: rotate(180deg); }

/* ================= 左侧：文档目录 ================= */
.docs-index {
  flex: 0 0 208px;
  width: 208px;
  min-width: 0;
  display: flex;
  flex-direction: column;
  min-height: 0;
  border-right: 1px solid #eef1f5;
  background: #fbfcfe;
  transition: flex-basis .2s ease, width .2s ease;
}
.docs-index.collapsed {
  flex: 0 0 44px;
  width: 44px;
}
.docs-index .index-head {
  flex: 0 0 auto;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  padding: 24px 10px 10px 16px;
}
.docs-index.collapsed .index-head {
  justify-content: center;
  padding: 24px 0 10px;
}
.index-head-copy {
  display: flex;
  align-items: baseline;
  gap: 7px;
  min-width: 0;
}
.index-eyebrow {
  font-size: 12px;
  font-weight: 600;
  letter-spacing: .04em;
  color: #64748b;
  white-space: nowrap;
}
.index-count {
  font-size: 11px;
  color: #a3adbd;
  font-variant-numeric: tabular-nums;
  white-space: nowrap;
}
.index-body {
  flex: 1 1 auto;
  min-height: 0;
  overflow-y: auto;
  padding: 0 8px 20px 8px;
  scrollbar-width: thin;
}

/* 搜索：低对比度的输入条，不抢目录的层级 */
.index-search {
  position: relative;
  display: block;
  margin: 0 6px 10px;
}
.index-search svg {
  position: absolute;
  left: 9px;
  top: 50%;
  transform: translateY(-50%);
  color: #aab3c2;
  pointer-events: none;
}
.index-search input {
  width: 100%;
  height: 28px;
  padding: 0 8px 0 26px;
  border: 1px solid #e8ecf3;
  border-radius: 6px;
  background: #fff;
  color: #334155;
  font-size: 12px;
  outline: none;
  transition: border-color .15s ease, box-shadow .15s ease;
}
.index-search input::placeholder { color: #aab3c2; }
.index-search input:focus {
  border-color: #c7d2fe;
  box-shadow: 0 0 0 2px rgba(79, 70, 229, .08);
}
.index-search input::-webkit-search-cancel-button { cursor: pointer; }

.index-empty {
  display: flex;
  align-items: center;
  justify-content: center;
  padding: 24px 12px;
  color: #a3adbd;
  font-size: 12px;
}

/* 分组标题：小字 + 计数，像书的目录分卷，不像菜单项 */
.index-section + .index-section { margin-top: 6px; }
.index-section-head {
  width: 100%;
  display: flex;
  align-items: center;
  gap: 6px;
  padding: 5px 8px;
  border: 0;
  border-radius: 5px;
  background: transparent;
  color: #8b95a7;
  font-size: 11.5px;
  font-weight: 600;
  letter-spacing: .03em;
  cursor: pointer;
  text-align: left;
}
.index-section-head:hover { color: #4f46e5; }
.index-section-title {
  flex: 1 1 auto;
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.index-section-count {
  flex: 0 0 auto;
  font-size: 10.5px;
  font-weight: 500;
  color: #b6bdcb;
  font-variant-numeric: tabular-nums;
}
.index-chevron {
  flex: 0 0 auto;
  color: #b6bdcb;
  transition: transform .18s ease;
}
.index-chevron.closed { transform: rotate(-90deg); }

.index-list {
  list-style: none;
  margin: 0;
  padding: 0;
}
.index-item {
  position: relative;
  width: 100%;
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 5px 8px 5px 10px;
  border: 0;
  border-radius: 4px;
  background: transparent;
  color: #46536b;
  font-size: 13px;
  line-height: 1.5;
  text-align: left;
  cursor: pointer;
  transition: color .12s ease, background-color .12s ease;
}
.index-item:hover {
  background: #f2f5fa;
  color: #1e293b;
}
.index-item.active {
  color: #3d38b8;
  font-weight: 600;
  background: #f4f5ff;
}
/* 选中标记＝左侧短竖线，不是菜单那种整块底色 */
.index-item.active::before {
  content: '';
  position: absolute;
  left: 0;
  top: 5px;
  bottom: 5px;
  width: 2px;
  border-radius: 2px;
  background: #4f46e5;
}
.index-item-label {
  flex: 1 1 auto;
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.index-item-tag {
  flex: 0 0 auto;
  padding: 0 4px;
  border: 1px solid #e8ecf3;
  border-radius: 3px;
  background: #fff;
  color: #94a3b8;
  font-size: 10px;
  font-weight: 500;
  line-height: 14px;
}
.index-item-date {
  flex: 0 0 auto;
  color: #b0b9c8;
  font-size: 10.5px;
  font-variant-numeric: tabular-nums;
}
.index-item.active .index-item-tag { border-color: #dcdcf7; color: #6f6ad6; }
.index-item.active .index-item-date { color: #8f8be0; }

/* 窄栏：目录点开时以浮层覆盖正文，不挤正文 */
.index-scrim {
  position: absolute;
  inset: 0;
  z-index: 5;
  background: rgba(15, 23, 42, .16);
}
.docs-index.overlay {
  position: absolute;
  top: 0;
  bottom: 0;
  left: 0;
  z-index: 6;
  width: 268px;
  flex-basis: 268px;
  background: #fbfcfe;
  border-right: 1px solid #e6eaf2;
  box-shadow: 16px 0 32px rgba(15, 23, 42, .14);
}

/* ================= 中间：正文 ================= */
.docs-content {
  flex: 1 1 auto;
  min-width: 0;
  min-height: 0;
  overflow-y: auto;
  background: #fff;
}
.guide-webpage {
  display: grid;
  grid-template-rows: auto minmax(0, 1fr);
  height: 100%;
}
.guide-webpage-bar {
  display: flex;
  justify-content: flex-end;
  padding: 4px 12px;
  border-bottom: 1px solid #e7ebf2;
  background: #fff;
}
.guide-webpage-bar a {
  color: #493da9;
  font-size: 12px;
  padding: 4px;
}
.guide-webpage iframe {
  display: block;
  width: 100%;
  height: 100%;
  border: 0;
}
.content-empty {
  display: flex;
  align-items: center;
  justify-content: center;
  height: 100%;
}
.empty-hint {
  text-align: center;
  color: #a3adbd;
}
.empty-hint p {
  margin: 10px 0 0;
  font-size: 13px;
}
.doc-body {
  max-width: 820px;
  margin: 0 auto;
  padding: 30px 40px 72px;
}
/* 三栏并排时正文只有 300 多像素：收紧留白、标题降一档，把宽度还给文字 */
.help-docs-viewer.is-compact .doc-body {
  padding: 24px 22px 60px;
}
.help-docs-viewer.is-compact .doc-title {
  font-size: 19px;
  line-height: 1.42;
}
.doc-head {
  position: relative;
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 16px;
  margin-bottom: 22px;
  padding-bottom: 16px;
  border-bottom: 1px solid #eef1f5;
}
.doc-head-main {
  min-width: 0;
}
.doc-title {
  margin: 0;
  font-size: 22px;
  font-weight: 700;
  line-height: 1.4;
  letter-spacing: -.01em;
  color: #0f172a;
  overflow-wrap: anywhere;
}
.doc-meta {
  margin-top: 8px;
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 4px 8px;
  font-size: 12px;
  color: #94a3b8;
}
/* 窄栏里宁可整段换行，也不要出现「2026-」/「11-26」被折成两截 */
.doc-meta > span { white-space: nowrap; }
.doc-kind { color: #64748b; }
.doc-meta-dot {
  width: 3px;
  height: 3px;
  border-radius: 50%;
  background: #cbd5e1;
}
.doc-toc-trigger {
  flex: 0 0 auto;
  display: inline-flex;
  align-items: center;
  gap: 5px;
  height: 26px;
  padding: 0 9px;
  border: 1px solid #e8ecf3;
  border-radius: 6px;
  background: #fff;
  color: #64748b;
  font-size: 11.5px;
  cursor: pointer;
  white-space: nowrap;
  transition: color .15s ease, border-color .15s ease;
}
.doc-toc-trigger:hover,
.doc-toc-trigger.open {
  color: #4f46e5;
  border-color: #c7d2fe;
}
.toc-popover {
  position: absolute;
  top: 100%;
  right: 0;
  z-index: 7;
  width: 240px;
  max-height: 60vh;
  overflow-y: auto;
  margin-top: 6px;
  padding: 8px 6px;
  border: 1px solid #e8ecf3;
  border-radius: 10px;
  background: #fff;
  box-shadow: 0 12px 32px rgba(15, 23, 42, .12);
}
.toc-pop-item {
  display: block;
  padding: 4px 8px;
  border-radius: 4px;
  color: #64748b;
  font-size: 12px;
  line-height: 1.55;
  cursor: pointer;
}
.toc-pop-item:hover { background: #f4f5ff; color: #3d38b8; }
.toc-pop-item.active { color: #3d38b8; font-weight: 600; }
.toc-pop-enter-active, .toc-pop-leave-active { transition: opacity .14s ease, transform .14s ease; }
.toc-pop-enter-from, .toc-pop-leave-to { opacity: 0; transform: translateY(-4px); }

/* ================= 右侧：本页目录 ================= */
.docs-toc {
  flex: 0 0 172px;
  width: 172px;
  display: flex;
  flex-direction: column;
  min-height: 0;
  border-left: 1px solid #eef1f5;
  background: #fff;
  transition: flex-basis .2s ease, width .2s ease;
}
/* 收起后只留一条 44px 竖栏（图标在里面），不留半空的白条 */
.docs-toc.collapsed {
  flex: 0 0 44px;
  width: 44px;
}
.docs-toc.collapsed .toc-head {
  justify-content: center;
  padding: 24px 0 8px;
}
.docs-toc.collapsed .toc-eyebrow { display: none; }
.toc-head {
  flex: 0 0 auto;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  padding: 24px 8px 8px 16px;
}
.toc-eyebrow {
  font-size: 11.5px;
  font-weight: 600;
  letter-spacing: .04em;
  color: #98a2b3;
  white-space: nowrap;
}
.toc-body {
  flex: 1 1 auto;
  min-height: 0;
  overflow-y: auto;
  padding: 2px 12px 24px 16px;
  scrollbar-width: thin;
}
.toc-empty {
  margin: 8px 0 0;
  color: #a3adbd;
  font-size: 12px;
}
.toc-nav {
  display: flex;
  flex-direction: column;
}
.toc-link {
  display: block;
  padding: 3px 6px 3px 11px;
  color: #7c8698;
  font-size: 12px;
  line-height: 1.55;
  text-decoration: none;
  cursor: pointer;
  overflow-wrap: anywhere;
  transition: color .12s ease;
}
.toc-link:hover { color: #3d38b8; }
.toc-link.toc-active {
  color: #3d38b8;
  font-weight: 700;
}
.toc-level-2 { font-weight: 500; }
.toc-level-3 { padding-left: 21px; }
.toc-level-4 { padding-left: 31px; color: #949eaf; }

/* ---- Markdown 正文渲染 ---- */
.markdown-body {
  overflow-wrap: anywhere;
  color: #334155;
  line-height: 1.8;
  font-size: 14.5px;
}
.markdown-body :deep(h1) {
  font-size: 1.55em;
  font-weight: 700;
  margin: 1.4em 0 0.6em;
  padding-bottom: 0.3em;
  border-bottom: 1px solid #eef1f5;
  color: #0f172a;
}
.markdown-body :deep(h2) {
  font-size: 1.25em;
  font-weight: 700;
  margin: 1.6em 0 0.6em;
  color: #16203a;
}
.markdown-body :deep(h3) {
  font-size: 1.08em;
  font-weight: 600;
  margin: 1.3em 0 0.5em;
  color: #253046;
}
.markdown-body :deep(h4) {
  font-size: 1em;
  font-weight: 600;
  margin: 1.1em 0 0.4em;
  color: #3b465c;
}
.markdown-body :deep(p) { margin: 0.65em 0; }
.markdown-body :deep(a) { color: #4f46e5; text-decoration: none; }
.markdown-body :deep(a:hover) { text-decoration: underline; }
.markdown-body :deep(ul),
.markdown-body :deep(ol) {
  padding-left: 1.6em;
  margin: 0.5em 0;
}
.markdown-body :deep(li) { margin: 0.28em 0; }
.markdown-body :deep(blockquote) {
  margin: 0.9em 0;
  padding: 6px 14px;
  background: #f7f6ff;
  border: 1px solid #ebe8ff;
  border-radius: 9px;
  color: #4338ca;
}
.markdown-body :deep(code) {
  font-family: 'SF Mono', 'Fira Code', 'JetBrains Mono', monospace;
  font-size: 0.88em;
  background: #f4f6fa;
  padding: 2px 6px;
  border-radius: 4px;
  color: #b0308f;
}
.markdown-body :deep(pre) { margin: 1em 0; }
.markdown-body :deep(.code-block) {
  border-radius: 8px;
  border: 1px solid #eef1f5;
  overflow-x: auto;
}
.markdown-body :deep(.code-block code) {
  background: transparent;
  padding: 14px 16px;
  display: block;
  color: #334155;
  font-size: 13px;
  line-height: 1.7;
}
.markdown-body :deep(table) {
  width: 100%;
  min-width: 0;
  border-collapse: collapse;
  margin: 1em 0;
  font-size: 13.5px;
}
.markdown-body :deep(th),
.markdown-body :deep(td) {
  border: 1px solid #eef1f5;
  padding: 9px 12px;
  text-align: left;
  vertical-align: top;
  white-space: normal;
}
.markdown-body :deep(th) {
  background: #f8fafc;
  font-weight: 600;
  color: #475569;
}
.markdown-body :deep(tr:nth-child(even)) { background: #fbfcfe; }
.markdown-body :deep(hr) {
  border: none;
  border-top: 1px solid #eef1f5;
  margin: 2em 0;
}
.markdown-body :deep(img) { max-width: 100%; border-radius: 6px; }
.markdown-body :deep(.mermaid-container) {
  margin: 1.2em 0;
  padding: 14px;
  background: #fbfcfe;
  border: 1px solid #eef1f5;
  border-radius: 8px;
  overflow-x: auto;
}
.markdown-body :deep(.mermaid) {
  display: flex;
  justify-content: center;
}
.markdown-body :deep(.mermaid-error) {
  color: #dc2626;
  font-size: 12px;
  padding: 12px;
  background: #fef2f2;
  border-radius: 6px;
  border: 1px solid #fecaca;
}

/* hljs theme overrides */
.markdown-body :deep(.hljs-keyword) { color: #a626a4; }
.markdown-body :deep(.hljs-string) { color: #50a14f; }
.markdown-body :deep(.hljs-comment) { color: #a0aec0; font-style: italic; }
.markdown-body :deep(.hljs-function) { color: #4078f2; }
.markdown-body :deep(.hljs-number) { color: #c0552b; }
.markdown-body :deep(.hljs-type) { color: #c18401; }

/* ---- 窄面板微调 ---- */
@media (max-width: 768px) {
  .doc-body { padding: 22px 20px 56px; }
}
</style>

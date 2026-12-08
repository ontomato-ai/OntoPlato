<template>
  <Teleport to="body">
    <div v-if="visible" class="gc-root">
      <!-- 章节选择器 -->
      <Transition name="gc-card" appear>
        <div v-if="showPicker" class="gc-backdrop" key="picker">
          <div class="gc-picker">
            <div class="gc-picker-head">
              <h2>{{ $t('引导中心') }}</h2>
              <p>{{ $t('选择一个章节开始学习，每章都可以随时回来重看。') }}</p>
            </div>
            <div class="gc-picker-list">
              <button
                v-for="ch in chapters"
                :key="ch.key"
                type="button"
                class="gc-picker-item"
                @click="pickChapter(ch.key)"
              >
                <strong>{{ ch.title }}</strong>
                <span>{{ ch.summary }}</span>
              </button>
            </div>
            <footer class="gc-footer">
              <span class="gc-footer-hint">{{ $t('按 Esc 可随时退出引导') }}</span>
              <button class="gc-btn gc-btn--ghost" @click="close">{{ $t('关闭') }}</button>
            </footer>
          </div>
        </div>
      </Transition>

      <!-- 讲解节（居中卡片） -->
      <Transition name="gc-card" appear>
        <div v-if="!showPicker && currentSection.kind === 'content'" class="gc-backdrop" key="content">
          <div class="gc-card">
            <button type="button" class="gc-chapter-bar" @click="showPicker = true">
              <span class="gc-chapter-bar-label">📖 {{ currentChapter.title }}</span>
              <span class="gc-chapter-bar-hint">{{ $t('切换章节') }}</span>
            </button>
            <div class="gc-card-body">
              <h2 class="gc-card-title">{{ currentSection.title }}</h2>
              <p class="gc-card-content">{{ currentSection.content }}</p>
              <ul v-if="currentSection.points?.length" class="gc-points">
                <li v-for="(p, i) in currentSection.points" :key="i">{{ p }}</li>
              </ul>
              <dl v-if="currentSection.glossary.length" class="gc-glossary">
                <template v-for="g in currentSection.glossary" :key="g.term">
                  <dt class="gc-glossary-term">{{ g.term }}</dt>
                  <dd class="gc-glossary-def">{{ g.definition }}</dd>
                </template>
              </dl>
              <div v-if="currentChapter.key === 'overview' && sectionIndex === 0" class="gc-allskip">
                <label class="gc-allskip-label">
                  <input type="checkbox" :checked="allSkipped" @change="onAllSkipChange" /> {{ $t('不再自动显示引导') }} </label>
              </div>
            </div>
            <footer class="gc-footer">
              <span class="gc-step-hint">{{ $t('第 {0} / {1} 节', [sectionIndex + 1, currentChapter.sections.length]) }}</span>
              <button class="gc-btn gc-btn--skip" @click="skipGuide">{{ $t('本次跳过') }}</button>
              <button v-if="sectionIndex > 0" class="gc-btn gc-btn--ghost" @click="prevSection">{{ $t('上一步') }}</button>
              <button class="gc-btn gc-btn--primary" @click="nextSection">
                {{ sectionIndex >= currentChapter.sections.length - 1 ? $t('完成本章') : $t('下一步') }}
              </button>
            </footer>
          </div>
        </div>
      </Transition>

      <!-- 高亮节（指向页面元素） -->
      <template v-if="!showPicker && currentSection.kind === 'spot'">
        <div class="gc-spotlight" :style="spotlightStyle" />
        <Transition name="gc-tip" appear>
          <div
            ref="tipRef"
            class="gc-tip"
            :class="{ 'gc-tip--centered': !spotFound }"
            :style="tipStyle"
            key="tip"
          >
            <button type="button" class="gc-chapter-bar gc-chapter-bar--tip" @click="showPicker = true">
              <span class="gc-chapter-bar-label">📖 {{ currentChapter.title }}</span>
              <span class="gc-chapter-bar-hint">{{ $t('切换章节') }}</span>
            </button>
            <h3 class="gc-tip-title">{{ currentSection.title }}</h3>
            <p class="gc-tip-content">{{ currentSection.content }}</p>
            <ul v-if="currentSection.points?.length" class="gc-points gc-points--tip">
              <li v-for="(p, i) in currentSection.points" :key="i">{{ p }}</li>
            </ul>
            <dl v-if="currentSection.glossary.length" class="gc-glossary">
              <template v-for="g in currentSection.glossary" :key="g.term">
                <dt class="gc-glossary-term">{{ g.term }}</dt>
                <dd class="gc-glossary-def">{{ g.definition }}</dd>
              </template>
            </dl>
            <div class="gc-tip-progress">
              <span v-for="i in currentChapter.sections.length" :key="i" class="gc-dot" :class="{ active: i - 1 === sectionIndex }" />
            </div>
            <footer class="gc-footer">
              <button class="gc-btn gc-btn--skip" @click="skipGuide">{{ $t('本次跳过') }}</button>
              <button v-if="sectionIndex > 0" class="gc-btn gc-btn--ghost" @click="prevSection">{{ $t('上一步') }}</button>
              <button class="gc-btn gc-btn--primary" @click="nextSection">
                {{ sectionIndex >= currentChapter.sections.length - 1 ? $t('完成本章') : $t('下一步') }}
              </button>
            </footer>
          </div>
        </Transition>
      </template>
    </div>
  </Teleport>
</template>

<script setup>
/**
 * 新手引导（引导中心）。
 *
 * ## 行为口径（2026-11 重写）
 *
 * 1. **自动出现一次**：新项目进入时打开，停在「总体流程」第一节；只有走完「总体流程」才算完成并
 *    写入 `datagov_onboarding_projects`，之后不再自动出现（重开入口：用户菜单 →「新手引导」）。
 * 2. **spot 节不点目标**：高亮节只负责（a）通过 `openMenu` 点左栏某一行切模块，（b）给 `target` 打聚光灯。
 *    绝不点击 target 本身——否则点到「质量评估」这类按钮会弹出真实弹框，把引导流程打断。
 * 3. **锚点找不到不再"假装高亮"**：`optional` 的节（插件未启用、面板未打开）降级为居中讲解卡；
 *    非 optional 的节会先尝试把外壳恢复到可高亮状态（退出「占满页面」、展开左栏、展开右栏），
 *    再重试定位，最后才降级。
 * 4. **浮框夹回可视区**：按目标矩形取优先方位后用自身尺寸夹回视口，避免长内容或靠边目标把浮框推出屏幕。
 */
import { ref, computed, watch, onMounted, onUnmounted, nextTick } from 'vue'
import { useRouter, useRoute } from 'vue-router'
import { useOnboarding } from './useOnboarding'
import { GUIDE_CHAPTERS, buildChapterView } from './guideCatalog'
import { t } from '@/i18n'

const props = defineProps({
  /**
   * 用户 2026-10-19：引导不再绑定项目，但「无项目」外壳里左栏模块行是**不可点**的
   * （点了只会提示先创建/选择项目）。此时 spot 节只做高亮、不点开模块，避免引导自己
   * 触发一串"请先建项目"的提示。
   */
  menuNavigationEnabled: { type: Boolean, default: true },
})

const emit = defineEmits(['completed'])

const router = useRouter()
const route = useRoute()
const {
  allSkipped,
  visible,
  tipSeen,
  shouldShow,
  open,
  reopen,
  close,
  getProgress,
  saveProgress,
  skipGuide,
  skipAutoShow,
  complete,
} = useOnboarding()

const chapters = GUIDE_CHAPTERS
const chapterKey = ref('overview')
const sectionIndex = ref(0)
const showPicker = ref(false)
const tipRef = ref(null)
const tipStyle = ref({ left: '-9999px', top: '0px' })
const spotlightStyle = ref({ display: 'none' })
/** 当前 spot 节是否真的找到了可高亮目标（false＝降级为居中讲解卡）。 */
const spotFound = ref(true)

const currentChapter = computed(() => buildChapterView(chapters.find(c => c.key === chapterKey.value) || chapters[0]))
const currentSection = computed(() => currentChapter.value.sections[sectionIndex.value] || currentChapter.value.sections[0] || { kind: 'content', title: '', content: '' })

const wait = ms => new Promise(resolve => setTimeout(resolve, ms))

/** 找到一个"真的可见"的锚点元素（折叠/隐藏的元素 rect 为 0，不能用作聚光灯目标）。
 *  `target` 允许是选择器数组：按**声明顺序**取第一个命中的锚点，
 *  例如「有内容时的画布 / 空态能力页」两个形态各挂一个锚点，谁在就高亮谁。 */
function findTarget(target) {
  const selectors = Array.isArray(target) ? target : [target]
  for (const selector of selectors) {
    if (!selector) continue
    let nodes = []
    try {
      nodes = document.querySelectorAll(selector)
    } catch (error) {
      continue
    }
    for (const el of nodes) {
      const rect = el.getBoundingClientRect()
      if (rect.width > 0 && rect.height > 0) return el
    }
  }
  return null
}

const anchorSelector = name => `[data-onboarding="${name}"]`

/**
 * 把外壳恢复到"左栏菜单可见"的状态。
 * - 右栏「占满页面」时左栏与中栏整体隐藏 → 先退出占满；
 * - 左栏被收起（只剩图标）时展开，聚光灯才框得住整行。
 * 判断依据是按钮自己的 aria-label（与界面同语言），不去猜像素宽度。
 */
async function ensureShellReady() {
  if (!findTarget(anchorSelector('shell-menu'))) {
    const maxBtn = document.querySelector(anchorSelector('toggle-maximize'))
    if (maxBtn) {
      maxBtn.click()
      await wait(420)
    }
  }
  const railToggle = document.querySelector(anchorSelector('rail-toggle'))
  if (railToggle && railToggle.getAttribute('aria-label') === t('展开左栏')) {
    railToggle.click()
    await wait(360)
  }
}

/** 右栏收起时，工作台内部的锚点不会渲染 —— 先展开右栏再定位。 */
async function ensureRightPanel(selector) {
  if (findTarget(selector)) return
  const btn = document.querySelector(anchorSelector('toggle-right'))
  if (btn && btn.getAttribute('aria-label') === t('展开工作台')) {
    btn.click()
    await wait(420)
  }
}

/** 轮询等待目标出现（切模块、面板挂载、懒加载都需要时间）。 */
async function waitForTarget(selector, timeout = 2400) {
  const deadline = Date.now() + timeout
  while (Date.now() < deadline) {
    const el = findTarget(selector)
    if (el) return el
    await wait(120)
  }
  return null
}

/** 点击左栏菜单锚点：整行是可点面，点它等于切换模块（并同步右栏标签）。 */
function clickAnchor(name) {
  const el = document.querySelector(anchorSelector(name))
  if (!el) return false
  el.click()
  return true
}

/** 按优先方位算出浮框位置，并用浮框自身尺寸夹回可视区。 */
function positionTip() {
  const section = currentSection.value
  if (section.kind !== 'spot' || !section.target) return
  const el = findTarget(section.target)
  if (!el) {
    spotFound.value = false
    spotlightStyle.value = { display: 'none' }
    tipStyle.value = { left: '50%', top: '50%', transform: 'translate(-50%, -50%)' }
    return
  }
  const rect = el.getBoundingClientRect()
  const pad = 6
  spotlightStyle.value = {
    display: 'block',
    top: `${Math.round(rect.top - pad)}px`,
    left: `${Math.round(rect.left - pad)}px`,
    width: `${Math.round(rect.width + pad * 2)}px`,
    height: `${Math.round(rect.height + pad * 2)}px`,
  }
  const gap = 16
  const tipW = tipRef.value?.offsetWidth || 460
  const tipH = tipRef.value?.offsetHeight || 240
  const vw = window.innerWidth
  const vh = window.innerHeight
  const placement = section.placement || 'right'
  let left
  let top
  if (placement === 'left') {
    left = rect.left - gap - tipW
    top = rect.top + rect.height / 2 - tipH / 2
  } else if (placement === 'bottom') {
    left = rect.left + rect.width / 2 - tipW / 2
    top = rect.bottom + gap
  } else if (placement === 'top') {
    left = rect.left + rect.width / 2 - tipW / 2
    top = rect.top - gap - tipH
  } else {
    left = rect.right + gap
    top = rect.top + rect.height / 2 - tipH / 2
  }
  left = Math.min(Math.max(left, 12), Math.max(12, vw - tipW - 12))
  top = Math.min(Math.max(top, 12), Math.max(12, vh - tipH - 12))
  spotFound.value = true
  tipStyle.value = { left: `${Math.round(left)}px`, top: `${Math.round(top)}px` }
}

/** 进入某一节：先恢复外壳状态，再按 openMenu 切模块，最后定位聚光灯。 */
let entering = false
async function enterSection() {
  const section = currentSection.value
  if (!visible.value || showPicker.value) return
  if (section.kind !== 'spot') {
    // 讲解卡居中展示，不需要锚点；但要把 spotlight/tip 的残留清掉
    spotlightStyle.value = { display: 'none' }
    spotFound.value = true
    return
  }
  if (entering) return
  entering = true
  try {
    // 复位，避免上一节的位置/尺寸参与本节测量
    tipStyle.value = { left: '-9999px', top: '0px' }
    spotlightStyle.value = { display: 'none' }
    spotFound.value = true
    await nextTick()

    await ensureShellReady()
    // 无项目外壳里左栏模块行不可点（点了只提示先建项目）：此时只高亮、不点开模块。
    if (section.openMenu && props.menuNavigationEnabled) {
      clickAnchor(section.openMenu)
      await wait(520)
    }
    await ensureRightPanel(section.target)
    await waitForTarget(section.target, section.optional ? 900 : 2400)
    await nextTick()
    positionTip()
    // 目标可能还在挂载（模块切过去后面板懒加载 / 路由型页面）：
    // 补一次定位，避免把"还没渲染出来"误判成永久降级为居中卡片。
    if (!spotFound.value) {
      await wait(700)
      await nextTick()
      positionTip()
    }
  } finally {
    entering = false
  }
}

function pickChapter(key) {
  chapterKey.value = key
  sectionIndex.value = 0
  showPicker.value = false
  saveProgress({ chapter: key, section: 0 })
}

function nextSection() {
  if (sectionIndex.value >= currentChapter.value.sections.length - 1) {
    // 只有完成「总体流程」才标记引导完成并触发提示；其他章节完成只关闭，不影响下次自动引导。
    if (chapterKey.value === 'overview') {
      complete()
      if (!tipSeen.value) emit('completed')
    } else {
      close()
    }
    return
  }
  sectionIndex.value += 1
  saveProgress({ chapter: chapterKey.value, section: sectionIndex.value })
}

function prevSection() {
  sectionIndex.value = Math.max(0, sectionIndex.value - 1)
  saveProgress({ chapter: chapterKey.value, section: sectionIndex.value })
}

function onAllSkipChange(e) {
  if (e.target.checked) skipAutoShow()
}

/** 用户菜单／帮助入口重开：总是先给章节选择器，再按上次进度定位。 */
function reopenGuide() {
  showPicker.value = true
  reopen()
  const progress = getProgress()
  const chapter = chapters.find(c => c.key === progress.chapter) ? progress.chapter : 'overview'
  const sections = (chapters.find(c => c.key === chapter)?.sections || []).length
  chapterKey.value = chapter
  sectionIndex.value = Math.min(Math.max(0, Number(progress.section) || 0), Math.max(0, sections - 1))
}

// ── 生命周期 ──
onMounted(() => {
  if (shouldShow()) {
    open()
    const progress = getProgress()
    const chapter = chapters.find(c => c.key === progress.chapter) ? progress.chapter : 'overview'
    const sections = (chapters.find(c => c.key === chapter)?.sections || []).length
    chapterKey.value = chapter
    sectionIndex.value = Math.min(Math.max(0, Number(progress.section) || 0), Math.max(0, sections - 1))
  } else {
    visible.value = false
  }
  void enterSection()
})

// 章节 / 节变化时重新定位（pickChapter / nextSection / prevSection 只改状态，定位统一在这里做）
watch([chapterKey, sectionIndex], () => { void enterSection() })
// 打开章节选择器时不定位；关掉后必要时要补一次定位
watch(showPicker, value => { if (!value) void enterSection() })
// openMenu 切模块会改路由：路由落定后**只重新贴一次位置**，不再触发导航（避免与 enterSection 互相递归）
watch(() => route.fullPath, async () => {
  if (!visible.value || showPicker.value) return
  if (currentSection.value.kind !== 'spot') return
  await nextTick()
  await wait(300)
  if (!entering) positionTip()
})

function onResize() {
  if (visible.value && !showPicker.value && currentSection.value.kind === 'spot') positionTip()
}
function onKeydown(event) {
  if (!visible.value) return
  if (event.key === 'Escape') {
    event.stopPropagation()
    close()
  }
}

/**
 * 目标位置会随面板滚动 / 内容懒加载变化，这里重新贴一次。
 * 用 requestAnimationFrame 合并同一帧内的多次触发，避免长列表渲染时每秒跑几十次。
 * 只监听 childList（挂载/卸载）与滚动，不监听 class/style 变化——那会在悬停时就疯狂触发。
 */
let rafId = 0
let resizeObserver = null
function scheduleReposition() {
  if (rafId) return
  rafId = requestAnimationFrame(() => {
    rafId = 0
    if (!visible.value || showPicker.value) return
    if (currentSection.value.kind !== 'spot') return
    positionTip()
  })
}

watch(visible, v => {
  if (v) {
    window.addEventListener('resize', onResize, { passive: true })
    // 面板内部滚动（资源树、画布）不冒泡到 window，用捕获阶段统一接住
    window.addEventListener('scroll', scheduleReposition, { passive: true, capture: true })
    window.addEventListener('keydown', onKeydown, true)
    resizeObserver = new MutationObserver(scheduleReposition)
    resizeObserver.observe(document.body, { childList: true, subtree: true })
  } else {
    window.removeEventListener('resize', onResize)
    window.removeEventListener('scroll', scheduleReposition, { capture: true })
    window.removeEventListener('keydown', onKeydown, true)
    if (resizeObserver) { resizeObserver.disconnect(); resizeObserver = null }
    if (rafId) { cancelAnimationFrame(rafId); rafId = 0 }
  }
})

onUnmounted(() => {
  window.removeEventListener('resize', onResize)
  window.removeEventListener('scroll', scheduleReposition, { capture: true })
  window.removeEventListener('keydown', onKeydown, true)
  if (resizeObserver) { resizeObserver.disconnect(); resizeObserver = null }
  if (rafId) { cancelAnimationFrame(rafId); rafId = 0 }
})

defineExpose({ open: reopenGuide, close })
</script>

<style scoped>
.gc-root { position: fixed; inset: 0; z-index: 2000; pointer-events: none; }

.gc-backdrop {
  position: fixed; inset: 0;
  background: rgba(13, 13, 23, 0.72);
  display: flex; align-items: center; justify-content: center;
  z-index: 2001; pointer-events: auto;
}

/* 章节选择器 */
.gc-picker {
  width: min(720px, 92vw); max-height: 82vh; overflow: auto;
  background: #1a1a2e; border-radius: 16px; color: #e0e0e0;
  box-shadow: 0 24px 64px rgba(0,0,0,0.5); padding: 24px;
}
.gc-picker-head h2 { margin: 0 0 6px; font-size: 20px; color: #fff; }
.gc-picker-head p { margin: 0 0 16px; font-size: 13px; color: #9090a8; }
.gc-picker-list { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 10px; }
.gc-picker-item {
  text-align: left; padding: 14px; border: 1px solid rgba(255,255,255,0.08);
  border-radius: 10px; background: rgba(255,255,255,0.03); color: inherit; cursor: pointer;
  transition: border-color 0.15s, background 0.15s;
}
.gc-picker-item:hover { border-color: rgba(108,99,255,0.5); background: rgba(108,99,255,0.08); }
.gc-picker-item strong { display: block; font-size: 14px; color: #fff; margin-bottom: 4px; }
.gc-picker-item span { display: block; font-size: 12px; color: #9090a8; line-height: 1.5; }

/* 讲解卡片 */
.gc-card {
  width: min(680px, 92vw); max-height: 86vh; overflow: auto;
  background: #1a1a2e; border-radius: 16px; color: #e0e0e0;
  box-shadow: 0 24px 64px rgba(0,0,0,0.5);
}
.gc-card-body { padding: 0 24px 8px; }
.gc-card-title { margin: 0 0 12px; font-size: 20px; font-weight: 700; color: #fff; }
.gc-card-content { margin: 0 0 14px; font-size: 14px; line-height: 1.75; color: #b0b0c0; }
.gc-points { margin: 0 0 14px; padding-left: 18px; }
.gc-points li { font-size: 13px; line-height: 1.7; color: #c0c0d0; margin-bottom: 4px; }
.gc-points--tip { margin: 0 0 10px; }

/* 章节条 */
.gc-chapter-bar {
  display: flex; align-items: center; gap: 8px; width: 100%;
  padding: 10px 20px; border: none; background: rgba(255,255,255,0.04);
  color: #c0c0d0; cursor: pointer; text-align: left;
}
.gc-card .gc-chapter-bar { border-bottom: 1px solid rgba(255,255,255,0.08); border-radius: 14px 14px 0 0; }
.gc-chapter-bar--tip { border-radius: 12px 12px 0 0; margin: -16px -20px 10px; width: auto; }
.gc-chapter-bar-label { font-size: 13px; font-weight: 600; }
.gc-chapter-bar-hint { margin-left: auto; font-size: 11px; color: #6c63ff; }

/* 术语（默认展开） */
.gc-glossary {
  margin: 12px 0 0; padding: 12px; border: 1px solid rgba(255,255,255,0.08);
  border-radius: 10px; background: rgba(255,255,255,0.03);
}
.gc-glossary-term { font-size: 12px; font-weight: 700; color: #8b86ff; margin-top: 8px; }
.gc-glossary-term:first-child { margin-top: 0; }
.gc-glossary-def { margin: 2px 0 0; font-size: 12px; line-height: 1.6; color: #a0a0b0; }

/* 高亮浮框 */
.gc-spotlight {
  position: fixed; z-index: 2001;
  border-radius: 8px;
  box-shadow: 0 0 0 9999px rgba(13, 13, 23, 0.68);
  pointer-events: none;
  transition: top 0.2s ease, left 0.2s ease, width 0.2s ease, height 0.2s ease;
}
.gc-tip {
  position: fixed; z-index: 2002; width: 460px;
  background: #1a1a2e; border-radius: 14px; padding: 16px 20px;
  color: #e0e0e0; box-shadow: 0 16px 48px rgba(0,0,0,0.45);
  pointer-events: auto; max-height: 80vh; overflow: auto;
  transition: opacity 0.18s ease;
}
/* 目标不存在（插件未启用等）时的降级形态：居中讲解卡，不假装高亮 */
.gc-tip--centered { border: 1px solid rgba(255,255,255,0.08); }
.gc-tip-title { margin: 8px 0 8px; font-size: 16px; font-weight: 700; color: #fff; }
.gc-tip-content { margin: 0 0 10px; font-size: 13px; line-height: 1.65; color: #b0b0c0; }
.gc-tip-progress { display: flex; gap: 5px; margin: 12px 0; }
.gc-dot { width: 7px; height: 7px; border-radius: 50%; background: rgba(255,255,255,0.15); }
.gc-dot.active { background: #6c63ff; }

/* 页脚与按钮 */
.gc-footer { display: flex; justify-content: flex-end; align-items: center; gap: 8px; padding: 14px 20px; }
.gc-tip .gc-footer { padding: 12px 0 0; border-top: 1px solid rgba(255,255,255,0.08); }
.gc-step-hint, .gc-footer-hint { margin-right: auto; font-size: 12px; color: #707080; }
.gc-btn {
  display: inline-flex; align-items: center; padding: 8px 16px;
  border-radius: 8px; border: none; font-size: 13px; font-weight: 600;
  cursor: pointer; transition: all 0.15s;
}
.gc-btn--primary { background: #6c63ff; color: #fff; }
.gc-btn--primary:hover { background: #5a52e0; }
.gc-btn--ghost { background: rgba(255,255,255,0.08); color: #c0c0d0; }
.gc-btn--ghost:hover { background: rgba(255,255,255,0.14); }
.gc-btn--skip { background: transparent; color: #707080; font-weight: 400; }
.gc-btn--skip:hover { color: #9090a0; }

/* 不再自动显示（用户级） */
.gc-allskip { margin-top: 12px; }
.gc-allskip-label { font-size: 13px; color: #808090; display: flex; align-items: center; gap: 6px; cursor: pointer; }
.gc-allskip-label input { accent-color: #6c63ff; }

/* 动画 */
.gc-card-enter-active, .gc-tip-enter-active { transition: opacity 0.25s ease, transform 0.25s ease; }
.gc-card-leave-active, .gc-tip-leave-active { transition: opacity 0.15s ease, transform 0.15s ease; }
.gc-card-enter-from { opacity: 0; transform: scale(0.96) translateY(8px); }
.gc-card-leave-to { opacity: 0; }
.gc-tip-enter-from { opacity: 0; transform: scale(0.96); }
.gc-tip-leave-to { opacity: 0; }

@media (max-width: 860px) {
  .gc-picker-list { grid-template-columns: 1fr; }
  .gc-tip { width: min(460px, calc(100vw - 24px)); }
}
</style>

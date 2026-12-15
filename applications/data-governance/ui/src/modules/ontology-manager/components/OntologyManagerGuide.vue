<script setup>
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import {
  ArrowRightOutlined,
  BookOutlined,
  BulbOutlined,
  CheckCircleOutlined,
  InfoCircleOutlined,
  RightOutlined,
  WarningOutlined,
} from '@ant-design/icons-vue'
import {
  ONTOLOGY_MANAGER_GUIDE_INTRO,
  ONTOLOGY_MANAGER_GUIDE_SECTIONS,
} from '../docs/ontologyManagerGuide.js'

const props = defineProps({
  focusKey: { type: String, default: '' },
})
const emit = defineEmits(['navigate'])

const sections = ONTOLOGY_MANAGER_GUIDE_SECTIONS
const activeKey = ref(sections[0]?.key || '')
let observer = null

const toc = computed(() => sections.map(item => ({
  key: item.key,
  title: item.title,
})))

function toneIcon(tone) {
  if (tone === 'warning') return WarningOutlined
  if (tone === 'success') return CheckCircleOutlined
  return InfoCircleOutlined
}

function jumpTo(key) {
  const target = document.getElementById(`guide-${key}`)
  if (!target) return
  activeKey.value = key
  target.scrollIntoView({ behavior: 'smooth', block: 'start' })
}

function openTarget(target) {
  if (!target) return
  emit('navigate', target)
}

watch(
  () => props.focusKey,
  async (key) => {
    if (!key) return
    const exists = sections.some(item => item.key === key)
    if (!exists) return
    await nextTick()
    jumpTo(key)
  },
)

onMounted(() => {
  if (typeof IntersectionObserver === 'undefined') return
  const candidates = sections
    .map(item => document.getElementById(`guide-${item.key}`))
    .filter(Boolean)
  if (!candidates.length) return
  observer = new IntersectionObserver(
    entries => {
      const visible = entries
        .filter(entry => entry.isIntersecting)
        .sort((left, right) => left.boundingClientRect.top - right.boundingClientRect.top)
      if (visible.length) {
        activeKey.value = String(visible[0].target.id).replace(/^guide-/, '')
      }
    },
    { rootMargin: '-12% 0px -70% 0px', threshold: 0 },
  )
  candidates.forEach(item => observer.observe(item))
})

onBeforeUnmount(() => {
  if (observer) observer.disconnect()
})
</script>

<template>
  <section class="manager-guide">
    <header class="manager-guide__header">
      <div>
        <span class="manager-guide__kicker"><BookOutlined /> {{ $t('说明文档') }}</span>
        <h2>{{ ONTOLOGY_MANAGER_GUIDE_INTRO.title }}</h2>
        <p>{{ ONTOLOGY_MANAGER_GUIDE_INTRO.subtitle }}</p>
      </div>
    </header>

    <div class="manager-guide__layout">
      <nav class="manager-guide__toc" :aria-label="$t('使用说明目录')">
        <span class="manager-guide__toc-label">{{ $t('目录') }}</span>
        <button
          v-for="item in toc"
          :key="item.key"
          type="button"
          class="manager-guide__toc-item"
          :class="{ 'manager-guide__toc-item--active': activeKey === item.key }"
          @click="jumpTo(item.key)"
        >
          {{ item.title }}
        </button>
      </nav>

      <div class="manager-guide__content">
        <section
          v-for="section in sections"
          :id="`guide-${section.key}`"
          :key="section.key"
          class="manager-guide__section"
        >
          <header class="manager-guide__section-heading">
            <h3>{{ section.title }}</h3>
            <p v-if="section.intro">{{ section.intro }}</p>
          </header>

          <template v-for="(block, index) in section.blocks" :key="index">
            <p v-if="block.type === 'p'" class="guide-paragraph">{{ block.text }}</p>

            <h4 v-else-if="block.type === 'h3'" class="guide-subheading">{{ block.text }}</h4>

            <aside
              v-else-if="block.type === 'tip'"
              class="guide-tip"
              :class="`guide-tip--${block.tone || 'info'}`"
            >
              <component :is="toneIcon(block.tone)" class="guide-tip__icon" />
              <div>
                <strong>{{ block.title }}</strong>
                <span>{{ block.text }}</span>
              </div>
            </aside>

            <div v-else-if="block.type === 'flow'" class="guide-flow">
              <template v-for="(item, flowIndex) in block.items" :key="flowIndex">
                <span class="guide-flow__chip">{{ item }}</span>
                <RightOutlined v-if="flowIndex < block.items.length - 1" class="guide-flow__arrow" />
              </template>
            </div>

            <table v-else-if="block.type === 'table'" class="guide-table">
              <thead>
                <tr>
                  <th v-for="column in block.columns" :key="column">{{ column }}</th>
                </tr>
              </thead>
              <tbody>
                <tr v-for="(row, rowIndex) in block.rows" :key="rowIndex">
                  <td v-for="(cell, cellIndex) in row" :key="cellIndex">{{ cell }}</td>
                </tr>
              </tbody>
            </table>

            <table v-else-if="block.type === 'terms'" class="guide-table guide-table--terms">
              <thead>
                <tr>
                  <th>{{ $t('术语') }}</th>
                  <th>{{ $t('英文') }}</th>
                  <th>{{ $t('含义') }}</th>
                  <th v-if="block.items.some(item => item.where)">{{ $t('出现位置') }}</th>
                </tr>
              </thead>
              <tbody>
                <tr v-for="(item, termIndex) in block.items" :key="termIndex">
                  <td><strong>{{ item.term }}</strong></td>
                  <td><code>{{ item.en }}</code></td>
                  <td>{{ item.meaning }}</td>
                  <td v-if="block.items.some(entry => entry.where)">{{ item.where || '-' }}</td>
                </tr>
              </tbody>
            </table>

            <ol v-else-if="block.type === 'steps'" class="guide-steps">
              <li v-for="(step, stepIndex) in block.items" :key="stepIndex">
                <div class="guide-steps__body">
                  <strong>{{ step.title }}</strong>
                  <span>{{ step.text }}</span>
                  <a-button
                    v-if="step.action"
                    type="link"
                    size="small"
                    @click="openTarget(step.action.target)"
                  >
                    {{ step.action.label }}
                    <ArrowRightOutlined />
                  </a-button>
                </div>
              </li>
            </ol>

            <pre v-else-if="block.type === 'code'" class="guide-code">{{ block.text }}</pre>

            <div v-else-if="block.type === 'faq'" class="guide-faq">
              <a-collapse accordion :bordered="false">
                <a-collapse-panel
                  v-for="(item, faqIndex) in block.items"
                  :key="faqIndex"
                  :header="`${faqIndex + 1}. ${item.q}`"
                >
                  <p>{{ item.a }}</p>
                </a-collapse-panel>
              </a-collapse>
            </div>

            <div
              v-else
              class="guide-tip guide-tip--info"
            >
              <BulbOutlined class="guide-tip__icon" />
              <div><strong>{{ $t('提示') }}</strong><span>{{ block.text || block }}</span></div>
            </div>
          </template>
        </section>
      </div>
    </div>
  </section>
</template>

<style scoped>
.manager-guide { min-width: 0; padding: 8px 0 12px; color: #344054; font-size: 14px; }
.manager-guide__header { display: flex; align-items: flex-end; justify-content: space-between; gap: 16px; margin-bottom: 14px; padding-bottom: 12px; border-bottom: 1px solid #e7ebf1; }
.manager-guide__header > div { display: grid; gap: 3px; }
.manager-guide__kicker { display: inline-flex; align-items: center; gap: 6px; color: #5872a5; font-size: 11px; font-weight: 650; letter-spacing: .5px; }
.manager-guide__header h2 { margin: 0; color: #22304b; font-size: 19px; }
.manager-guide__header p { margin: 0; color: #667085; font-size: 12px; }
.manager-guide__layout { display: grid; grid-template-columns: 200px minmax(0, 1fr); gap: 20px; align-items: start; }
.manager-guide__toc { position: sticky; top: 0; display: grid; gap: 2px; padding: 10px 8px; border: 1px solid #e7ebf1; border-radius: 8px; background: #fbfcfe; }
.manager-guide__toc-label { padding: 2px 8px 6px; color: #8a95a6; font-size: 10px; font-weight: 700; letter-spacing: .5px; }
.manager-guide__toc-item { display: block; padding: 7px 9px; border: 0; border-radius: 5px; background: transparent; color: #526176; cursor: pointer; font-size: 12px; text-align: left; }
.manager-guide__toc-item:hover { background: #f1f4fa; color: #344054; }
.manager-guide__toc-item--active { background: #eef0ff; color: #4b46dc; font-weight: 700; }
.manager-guide__content { display: grid; gap: 26px; min-width: 0; scroll-margin-top: 10px; }
.manager-guide__section { display: grid; gap: 10px; min-width: 0; scroll-margin-top: 10px; }
.manager-guide__section-heading { display: grid; gap: 3px; padding-bottom: 8px; border-bottom: 1px solid #edf0f4; }
.manager-guide__section-heading h3 { margin: 0; color: #22304b; font-size: 16px; }
.manager-guide__section-heading p { margin: 0; color: #718096; font-size: 12px; line-height: 1.6; }
.guide-paragraph { margin: 0; color: #475467; font-size: 13px; line-height: 1.75; }
.guide-subheading { margin: 8px 0 0; color: #344054; font-size: 14px; }
.guide-tip { display: flex; align-items: flex-start; gap: 9px; padding: 11px 12px; border: 1px solid #d5e4f7; border-radius: 7px; background: #f6faff; }
.guide-tip__icon { flex: 0 0 auto; margin-top: 2px; color: #3f6fd1; font-size: 15px; }
.guide-tip > div { display: grid; gap: 3px; }
.guide-tip strong { color: #22304b; font-size: 13px; }
.guide-tip span { color: #526176; font-size: 12px; line-height: 1.7; }
.guide-tip--success { border-color: #cfe8da; background: #f3fbf6; }
.guide-tip--success .guide-tip__icon { color: #16704a; }
.guide-tip--warning { border-color: #efd39d; background: #fff9ed; }
.guide-tip--warning .guide-tip__icon { color: #b54708; }
.guide-flow { display: flex; align-items: center; flex-wrap: wrap; gap: 6px; }
.guide-flow__chip { padding: 5px 10px; border: 1px solid #d8e0eb; border-radius: 20px; background: #fff; color: #344054; font-size: 12px; }
.guide-flow__arrow { color: #9aa4b3; font-size: 10px; }
.guide-table { width: 100%; border-collapse: collapse; font-size: 12px; }
.guide-table th, .guide-table td { padding: 8px 10px; border: 1px solid #e7ebf1; text-align: left; vertical-align: top; }
.guide-table th { background: #f6f8fb; color: #475467; font-weight: 650; white-space: nowrap; }
.guide-table td { color: #526176; line-height: 1.6; }
.guide-table td code { color: #245dc7; font-size: 11px; }
.guide-table--terms td:first-child { min-width: 118px; }
.guide-table--terms td:first-child strong { color: #344054; font-weight: 650; }
.guide-table--terms td:nth-child(3) { min-width: 220px; }
.guide-steps { display: grid; gap: 8px; margin: 0; padding: 0; list-style: none; counter-reset: guide-step; }
.guide-steps li { display: grid; grid-template-columns: 26px minmax(0, 1fr); gap: 9px; padding: 10px 11px; border: 1px solid #e7ebf1; border-radius: 7px; background: #fff; }
.guide-steps li::before { display: inline-grid; width: 24px; height: 24px; place-items: center; border-radius: 50%; background: #eef0ff; color: #4b46dc; content: counter(guide-step); counter-increment: guide-step; font-size: 12px; font-weight: 700; }
.guide-steps__body { display: grid; gap: 3px; justify-items: start; min-width: 0; }
.guide-steps__body strong { color: #344054; font-size: 13px; }
.guide-steps__body span { color: #667085; font-size: 12px; line-height: 1.65; }
.guide-steps__body .ant-btn { padding-left: 0; font-size: 12px; }
.guide-faq { border: 1px solid #e7ebf1; border-radius: 7px; background: #fff; }
.guide-faq :deep(.ant-collapse-item) { border-bottom: 1px solid #edf0f4; }
.guide-faq :deep(.ant-collapse-item:last-child) { border-bottom: 0; }
.guide-faq :deep(.ant-collapse-header) { color: #344054; font-size: 13px; font-weight: 600; }
.guide-faq :deep(.ant-collapse-content-box) { padding-top: 0; }
.guide-faq p { margin: 0; color: #526176; font-size: 12px; line-height: 1.7; }
.guide-code { margin: 0; padding: 12px 14px; overflow-x: auto; border-radius: 7px; background: #101828; color: #d0d5dd; font-size: 11px; line-height: 1.65; white-space: pre; }
@media (max-width: 1100px) {
  .manager-guide__layout { grid-template-columns: 1fr; }
  .manager-guide__toc { position: static; display: flex; flex-wrap: wrap; gap: 4px 8px; }
  .manager-guide__toc-label { width: 100%; }
  .manager-guide__toc-item { border: 1px solid #e3e8f2; background: #fff; }
}
</style>

<template>
  <section
    class="ai-workspace-empty"
    :class="`variant-${variant}`"
  >
    <!-- 用户 2026-10-16：空态保留**一句标题**（可以这样开始 / 数据同步助手）；
         原来的副标题那类解释文字不要。 -->
    <h3
      v-if="content.title"
      class="empty-title"
    >
      {{ content.title }}
    </h3>

    <!-- Migration note: the domain connections are the platform's, not DataGov's. -->
    <p v-if="platformSources.length" class="empty-platform-sources" data-platform-sources>
      {{ t('平台连接') }}：{{ platformSources.map(source => source.adapterType).join(' / ') }}
      <span v-if="platformTables.length" data-platform-tables>
        · {{ t('平台表') }}（{{ platformSchema }}）：{{ platformTables.length }} 张
      </span>
    </p>

    <ul v-if="platformTables.length" class="empty-platform-tables" data-platform-table-list>
      <li v-for="table in platformTables" :key="table.name">
        <button type="button" class="empty-platform-table-row" @click="togglePlatformTable(table.name)">
          <span class="empty-platform-table-name">{{ table.name }}</span>
          <span class="empty-platform-table-meta">{{ (table.columns || []).length }} 字段</span>
        </button>
        <ul v-if="expandedPlatformTable === table.name" class="empty-platform-columns" data-platform-column-list>
          <li v-for="column in table.columns || []" :key="column.name">
            {{ column.name }} · {{ column.type }}<template v-if="column.nullable"> · 可空</template>
          </li>
        </ul>
      </li>
    </ul>

    <nav
      v-if="variant === 'modeling' && openGettingStartedDoc"
      class="getting-started"
      :aria-label="t('新手指南')"
    >
      <button
        v-for="doc in gettingStartedDocs"
        :key="doc.path"
        type="button"
        class="getting-started-link"
        @click="openGettingStartedDoc(doc.path)"
      >
        {{ t(doc.title) }}
        <ArrowRightOutlined aria-hidden="true" />
      </button>
    </nav>

    <!-- 用户 2026-10-16：顶部那两句说明文字没必要，删掉；入口本身自带文字，不需要再解释一遍。 -->
    <div class="empty-suggestion-area">
      <!-- 用户 2026-10-16：无项目时这些动作不可用（它们都依赖当前项目的本体/数据源）——
           整块置灰并禁用点击，上方给一行说明；「不选择项目」状态下用户仍可正常跟 AI 对话。 -->
      <p
        v-if="!projectReady"
        class="empty-projectless-hint"
      >
        {{ t('这些动作需要先创建或选择一个项目；现在可以直接在下面跟 AI 聊，让它帮你建项目。') }}
      </p>

      <div
        class="empty-suggestion-list"
        :class="{ 'is-projectless': !projectReady }"
      >
        <!-- 按依据切入：等宽三格（用户 2026-10-16：那句 caption 去掉 —— 三格自身的
             图标 + 名称 + 依据已经自解释）。 -->
        <div
          v-if="chatActions.length"
          class="angle-card"
        >
          <div class="angle-grid">
            <a-tooltip
              v-for="(action, index) in chatActions"
              :key="action.title"
              :title="action.description || ''"
              placement="top"
              :mouse-enter-delay="0.25"
            >
              <button
                type="button"
                class="suggestion-chip suggestion-reveal"
                :style="{ '--suggestion-delay': revealSuggestionDelay(index + 1) }"
                :aria-label="action.description ? `${shortLabel(action)}：${action.description}` : shortLabel(action)"
                @click="handleActionClick(action)"
              >
                <span
                  class="chip-icon"
                  aria-hidden="true"
                >
                  <CommentOutlined v-if="action.icon === 'interview'" />
                  <QuestionCircleOutlined v-else-if="action.icon === 'question'" />
                  <DatabaseOutlined v-else-if="action.icon === 'database'" />
                  <BuildOutlined v-else-if="action.icon === 'guided'" />
                  <ApartmentOutlined v-else-if="action.icon === 'skeleton'" />
                  <SearchOutlined v-else-if="action.icon === 'inspect'" />
                  <FileTextOutlined v-else />
                </span>
                <span class="chip-copy">
                  <strong>{{ shortLabel(action) }}</strong>
                  <em v-if="action.hint">{{ action.hint }}</em>
                </span>
              </button>
            </a-tooltip>
          </div>
        </div>

        <!-- ③ AI 建模（用户 2026-10-16 第五轮：**挪到三格下面**）：紧凑按钮（不是大卡），
             点的不是固定提示词 —— 按项目状态给出不同推进方式，右侧带一行「当前建议」。
             用户 2026-10-19：无项目时与上面的动作一致置灰（它同样依赖当前项目的建模状态，
             原来会带着上一个项目的「当前建议」，切到"不选择项目"后面板看着没更新）。 -->
        <div
          v-if="variant !== 'sync'"
          class="advance-row"
          :class="{ 'is-projectless': !projectReady }"
        >
          <button
            type="button"
            class="advance-button suggestion-reveal"
            :aria-label="`${t('AI 建模')}：${advanceHint}`"
            @click="openAdvanceModal"
          >
            <span
              class="advance-icon"
              aria-hidden="true"
            >
              <AiSparkleIcon />
            </span>
            <span class="advance-text">{{ $t('AI 建模') }}</span>
            <span
              v-if="advanceHint && projectReady"
              class="advance-hint"
            >{{ advanceHint }}</span>
            <ArrowRightOutlined
              class="advance-arrow"
              aria-hidden="true"
            />
          </button>
        </div>

        <!-- ④ 直接操作式：轻量条目（打开面板，不经过对话）—— 用"图标 + 标题 + 说明"，不是按钮。
             用户 2026-10-16：去掉「直接操作」这个分组标题（条目本身已讲清用途）。 -->
        <div
          v-if="manualActions.length"
          class="suggestion-group"
        >
          <div class="suggestion-links">
            <a-tooltip
              v-for="(action, index) in manualActions"
              :key="action.title"
              :title="''"
              placement="top"
            >
              <button
                type="button"
                class="suggestion-link suggestion-reveal"
                :style="{ '--suggestion-delay': revealSuggestionDelay(index + 4) }"
                :aria-label="`${shortLabel(action)}：${action.description || ''}`"
                @click="handleActionClick(action)"
              >
                <span
                  class="link-icon"
                  aria-hidden="true"
                >
                  <LinkOutlined v-if="action.icon === 'mapping'" />
                  <DeploymentUnitOutlined v-else-if="action.icon === 'canvas'" />
                  <FileTextOutlined v-else />
                </span>
                <span class="link-content">
                  <strong>{{ shortLabel(action) }}</strong>
                  <em v-if="action.description">{{ action.description }}</em>
                </span>
                <ArrowRightOutlined
                  class="link-arrow"
                  aria-hidden="true"
                />
              </button>
            </a-tooltip>
          </div>
        </div>
      </div>

      <!-- ④ 认知轮播（用户 2026-10-16 第二轮）：**只占一行高**、可上下滚动、多条自动轮播。
           内容回答的是"认知问题"（本体建模没有唯一正确答案 / 可以分步推进），
           多条轮播既讲清楚又不占地方；hover 时暂停自动轮播，用户可以自己滚。 -->
      <div
        v-if="variant !== 'sync' && cognitionTips.length"
        class="cognition-ticker"
        :aria-label="$t('关于本体建模的几点说明')"
        @mouseenter="cognitionPaused = true"
        @mouseleave="cognitionPaused = false"
        @focusin="cognitionPaused = true"
        @focusout="cognitionPaused = false"
      >
        <BulbOutlined
          class="cognition-icon"
          aria-hidden="true"
        />
        <div
          ref="cognitionScrollRef"
          class="cognition-scroll"
        >
          <p
            v-for="(tip, index) in cognitionTips"
            :key="index"
            class="cognition-line"
          >
            {{ tip }}
          </p>
        </div>
      </div>
    </div>

    <!-- 推进方式弹框：把"按状态可选的几种推进方式"摆出来，推荐项在最上面。
         用户 2026-10-16：有的人老是不知道可以分步推进 —— 这里把"分步"明确成一个可选项。 -->
    <a-modal
      v-model:open="advanceModalOpen"
      :title="$t('怎么推进本体建模？')"
      :footer="null"
      :width="560"
      centered
    >
      <p class="advance-modal-intro">
        {{ t('选一种推进方式，我会把对应的指令填进输入框（你确认后再发送）。推荐项按当前项目状态给出。') }}
      </p>
      <div class="advance-options">
        <button
          v-for="option in advanceOptions"
          :key="option.key"
          type="button"
          class="advance-option"
          :class="{ recommended: option.recommended }"
          @click="chooseAdvanceOption(option)"
        >
          <span class="advance-option-main">
            <strong>{{ option.label }}</strong>
            <em>{{ option.when }}</em>
          </span>
          <a-tag
            v-if="option.recommended"
            color="processing"
          >
            {{ $t('推荐') }}
          </a-tag>
        </button>
      </div>
      <p class="advance-modal-note">
        {{ t('本体模型可以按当前业务目标分步建设，数据源可按需选用。') }}
      </p>
    </a-modal>
  </section>
</template>

<script setup lang="ts">
import { computed, inject, onBeforeUnmount, onMounted, ref } from 'vue'
import {
  ApartmentOutlined,
  ArrowRightOutlined,
  BuildOutlined,
  BulbOutlined,
  CommentOutlined,
  DatabaseOutlined,
  DeploymentUnitOutlined,
  FileTextOutlined,
  LinkOutlined,
  QuestionCircleOutlined,
  SearchOutlined,
} from '@ant-design/icons-vue'
import AiSparkleIcon from '@/components/icons/AiSparkleIcon.vue'
import { t } from '@/i18n'
import { gettingStartedDocs } from '@/content/getting-started'
import { buildOntologyAdvanceOptions } from '@/utils/ontologyAdvancePlan'
import { ontologyRollbackState } from '@/views/project-workbench/ontologyRollbackState.js'
import { requestOntoPlatoSources, requestOntoPlatoSourceTables } from '@/utils/ontoplatoSourcesHandoff.js'
import { railCounts, railOntologyRollbacks, railOntologyVersions } from '@/views/project-workbench/railCountsState'

const openGettingStartedDoc = inject<((path: string) => void) | null>('openGettingStartedDoc', null)

const props = withDefaults(defineProps<{
  variant?: 'modeling' | 'sync'
  projectId?: number | null
}>(), {
  variant: 'modeling',
  projectId: null,
})

/** 用户 2026-09-30：无项目（"不选择项目"）时，依赖项目的动作要置灰 —— 判断依据就是 projectId。 */
const projectReady = computed(() => Number(props.projectId || 0) > 0)
const platformSources = ref([])
const platformTables = ref([])
const expandedPlatformTable = ref('')
function togglePlatformTable(name) {
  expandedPlatformTable.value = expandedPlatformTable.value === name ? '' : name
}
const platformSchema = ref('')
onMounted(async () => {
  try {
    const result = await requestOntoPlatoSources()
    platformSources.value = Array.isArray(result) ? result : []
  } catch {
    platformSources.value = []
  }
  try {
    const listing = await requestOntoPlatoSourceTables({ limit: 8 })
    platformTables.value = Array.isArray(listing?.tables) ? listing.tables : []
    platformSchema.value = typeof listing?.schema === 'string' ? listing.schema : ''
  } catch {
    platformTables.value = []
  }
})

const emit = defineEmits<{
  (event: 'selectPrompt', action: Record<string, any>): void
  (event: 'modelingAction', action: string): void
  (event: 'autoSend', action: Record<string, any>): void
}>()

/** 壳体桥（ProjectLayout provide）：只读用它的能力值给出状态建议，不反向驱动任何行为。 */
const shellBridge: any = inject('projectShellBridge', null)

/** 项目当前状态：版本号 / 对象数 / 发布检查阻断数 / 能不能发布 / 是否刚回退 / 规模。 */
const ontologyState = computed(() => {
  const pid = Number(props.projectId || 0)
  // 用户 2026-10-19：**没有项目时不能读壳桥 / 按项目缓存里的状态** —— 那些还是上一个项目的
  // 版本号与阻断数，会让"不选择项目"的空态继续显示上一个项目的「当前建议：先修发布检查…」。
  if (!pid) {
    return {
      versionLabel: '',
      objectCount: 0,
      blockingCount: 0,
      canPublish: false,
      rolledBack: false,
      datasourceCount: 0,
      knowledgeCount: 0,
    }
  }
  const capabilities = shellBridge?.capabilities || {}
  const counts = Number(railCounts.projectId || 0) === pid ? (railCounts.counts || {}) : {}
  const rollback = pid ? railOntologyRollbacks[pid] : null
  const versionLabel = (pid && railOntologyVersions[pid]) || capabilities.ontologyVersionLabel || ''
  const objectCount = Number(counts['ontology.model'] || 0)
  return {
    versionLabel,
    objectCount: Number.isFinite(objectCount) ? objectCount : 0,
    blockingCount: Number(capabilities.governanceTodoBlockingCount || 0) || 0,
    canPublish: capabilities.canPublishOntology === true,
    rolledBack: ontologyRollbackState(rollback) === 'restored',
    datasourceCount: Number(counts['ontology.data'] || 0) || 0,
    knowledgeCount: Number(counts['ontology.knowledge'] || 0) || 0,
  }
})

const advanceOptions = computed(() => buildOntologyAdvanceOptions(ontologyState.value))
const advanceHint = computed(() => {
  const recommended = advanceOptions.value.find((item: any) => item.recommended)
  if (!recommended) return ''
  return t('当前建议：{0}', [recommended.label])
})

const advanceModalOpen = ref(false)
function openAdvanceModal() {
  if (!projectReady.value) return
  advanceModalOpen.value = true
}
function chooseAdvanceOption(option: Record<string, any>) {
  advanceModalOpen.value = false
  emit('selectPrompt', {
    title: option.label,
    description: option.when,
    prompt: option.prompt,
    action_key: option.key,
    module: 'ontology_modeling',
  })
}

/**
 * 认知轮播（用户 2026-10-16）：只占一行高，多条自动上下轮播，hover / 聚焦时暂停。
 * 内容回答"认知问题"——本体建模没有唯一正确答案、什么算好本体、什么能发布、可以分步推进，
 * 口径与 `docs/architecture/2026-09-21-字段映射与门禁口径总纲.md` 对齐。
 * 每条都控制在一行内（约 40 字以内），否则轮播条会截断。
 */
const cognitionTips = [
  t('按当前业务目标选择要建模的数据源、表和字段。'),
  t('发布前查看发布检查，确认当前版本是否可以发布。'),
  t('发布检查只拦"发不出去"的问题，不要求一次做到完美。'),
  t('不必一次做完：先把一条链路发布跑通，再逐步扩大范围。'),
  t('不确定从哪开始，就直接跟 AI 说清业务，让它先给一版方案再一起改。'),
]
const cognitionScrollRef = ref<HTMLElement | null>(null)
const cognitionPaused = ref(false)
let cognitionTimer: ReturnType<typeof setInterval> | null = null
let cognitionIndex = 0

function advanceCognition() {
  const el = cognitionScrollRef.value
  if (!el || cognitionPaused.value) return
  const line = el.querySelector('.cognition-line') as HTMLElement | null
  const step = line?.offsetHeight || 22
  cognitionIndex = (cognitionIndex + 1) % cognitionTips.length
  el.scrollTo({ top: cognitionIndex * step, behavior: 'smooth' })
}

onMounted(() => {
  // 尊重"减少动效"偏好：不开自动轮播（仍可手动滚动）
  const reduceMotion = typeof window !== 'undefined'
    && typeof window.matchMedia === 'function'
    && window.matchMedia('(prefers-reduced-motion: reduce)').matches
  if (reduceMotion || cognitionTips.length <= 1) return
  cognitionTimer = setInterval(advanceCognition, 4500)
})

onBeforeUnmount(() => {
  if (cognitionTimer) clearInterval(cognitionTimer)
  cognitionTimer = null
})

// 新建会话时的快捷方式（`tier` 决定呈现形态；AI 建模单独渲染，见模板 ①）：
//   - chip：对话式芯片（访谈 / 问题驱动 / 数据驱动）——点了把引导词填进输入框，由用户确认发送；
//   - link：直接操作式条目（按数据源铺本体 / 手动建模）——点了直接打开面板，不经过对话。
const quickStartActions: Record<string, any>[] = [
  {
    title: t('建模业务需求访谈'),
    description: t('由 AI 逐题访谈，梳理业务背景、对象、流程、规则与口径，边聊边沉淀，最后生成需求访谈纪要。'),
    prompt: t('请以访谈方式引导我梳理业务需求，逐题问答并沉淀为知识资产。'),
    action_key: 'business_requirements_interview',
    module: 'business_interview',
    icon: 'interview',
    hint: t('先聊清业务'),
    tier: 'chip',
    group: 'chat',
    // 用户 2026-10-16：这里原来带 autoSend（点了直接开对话）——现在**所有入口行为一致**：
    // 点击只把指令填进输入框，由用户确认后再发送，不再自动起会话。
  },
  {
    title: t('业务/问题驱动建模'),
    description: t('结合项目知识、业务问题与文档，先定对象边界与关系主路径。'),
    prompt: t('请结合项目知识、业务问题和文档，设计本体对象、属性与关系。'),
    action_key: 'question_knowledge_driven',
    module: 'ontology_modeling',
    icon: 'question',
    hint: t('从业务问题出发'),
    tier: 'chip',
    group: 'chat',
  },
  {
    title: t('数据驱动建模'),
    description: t('从数据源 Schema 与样本出发，发现对象、属性与关系边界。'),
    prompt: t('请读取数据源 Schema 与样本，识别对象、属性与关系。'),
    action_key: 'schema_discovery_driven',
    module: 'ontology_modeling',
    icon: 'database',
    hint: t('从数据源结构出发'),
    tier: 'chip',
    group: 'chat',
  },
  {
    title: t('按数据源铺本体'),
    // 用户 2026-10-16：原来那句"按数据源 Schema 一次铺好：表→对象、列→属性、外键→关系（零 AI、确定性），复核后一次写入"
    // 一行放不下、被省略号截断 —— 精简成一句短语（细节在画布里，不需要在这里讲完）。
    description: t('按表/列/外键直接铺出对象与关系'),
    action: 'direct-mapping-modeling',
    icon: 'mapping',
    tier: 'link',
    group: 'manual',
  },
  {
    title: t('手动建模'),
    description: t('打开画布，拖拽出对象、属性与关系'),
    action: 'manual-modeling-canvas',
    icon: 'canvas',
    tier: 'link',
    group: 'manual',
  },
]

const syncFallbackActions: Record<string, any>[] = [
  {
    title: t('检查同步准备'),
    description: t('先复核映射规则完成度和当前阻断项。'),
    prompt: t('请只读复核当前项目的映射规则完成度和阻断项。'),
    action_key: 'inspect_mapping_readiness',
    module: 'mapping_rule_design',
    tier: 'chip',
    group: 'sync',
    primary: true,
  },
  {
    title: t('打开数据同步'),
    description: t('进入数据同步页面查看目标配置和真实可操作入口。'),
    prompt: t('请带我进入当前项目的数据同步页面，并指出当前可操作项。'),
    action_key: 'open_data_sync',
    module: 'platform_navigation_assistant',
    tier: 'chip',
    group: 'sync',
  },
]

// 芯片上只显示短语，完整描述放进 hover tips（用户 2026-09-29）。
const SHORT_LABELS: Record<string, string> = {
  '建模业务需求访谈': t('需求访谈'),
  '业务/问题驱动建模': t('问题驱动'),
  '数据驱动建模': t('数据驱动'),
  '手动建模': t('手动建模'),
  '手动建模画布': t('建模画布'),
  '检查同步准备': t('同步准备'),
  '打开数据同步': t('打开同步'),
}
function shortLabel(action: Record<string, any> = {}) {
  return SHORT_LABELS[String(action.title || '')] || String(action.title || '')
}

const content = computed(() => ({
  // 用户 2026-10-16：空态保留一句标题（不给副标题 —— 解释性文字都删了）；variant 决定用哪一组入口。
  title: props.variant === 'sync' ? t('数据同步助手') : t('可以这样开始'),
  actions: props.variant === 'sync' ? syncFallbackActions : quickStartActions,
}))

const chatActions = computed(() => (content.value.actions || []).filter((item: Record<string, any>) => item.tier === 'chip'))
const manualActions = computed(() => (content.value.actions || []).filter((item: Record<string, any>) => item.tier === 'link'))

function handleActionClick(action: Record<string, any>) {
  if (action.action) {
    emit('modelingAction', action.action)
    return
  }
  if (action.autoSend) {
    emit('autoSend', action)
    return
  }
  emit('selectPrompt', action)
}

function revealSuggestionDelay(index: number) {
  return `${Math.min(index, 4) * 70}ms`
}
</script>

<style scoped>
:global(:root[data-datagov-shell='ontoplato']) .ai-workspace-empty {
  --workbench-guide-ink: var(--color-accent);
  --workbench-guide-hover: var(--color-accent-soft);
  --workbench-guide-border: var(--color-accent-border);
}

/* 新会话占位页（用户 2026-10-16 第二轮）。
   设计口径：
   ① AI 建模是**普通大小的提示词按钮**，不搞大卡；它右侧带一行「当前建议」，点开选推进方式；
   ② 对话式（芯片）/ 直接操作（轻量条目）两档，避免"一排全是按钮"；
   ③ 空态必须讲清认知：本体模型没有唯一正确答案，可以分步推进；
   ④ 禁止左侧竖条装饰（用户全局口径），强调一律用底色 / 圆角 / 图标 / 层级；
   ⑤ 整块宽 620px、垂直居中。 */
.ai-workspace-empty {
  min-height: 100%;
  display: flex;
  flex-direction: column;
  justify-content: center;
  align-items: center;
  gap: 10px;
  padding: 0 8px 24px;
  color: #334155;
}

/* 空态那句标题：只保留标题，不加副标题（用户 2026-10-16）。语气克制：小一号、灰一点。 */
.empty-platform-sources {
  margin: 2px 0 6px;
  font-size: 12px;
  color: var(--color-text-secondary, #4b5563);
}
.empty-title {
  width: 100%;
  max-width: 620px;
  margin: 0 0 10px;
  color: #475569;
  font-size: 14px;
  font-weight: 640;
  line-height: 1.4;
  text-align: center;
}

.empty-suggestion-area {
  width: 100%;
  max-width: 620px;
  margin-top: 12px;
}

.getting-started {
  display: flex;
  flex-wrap: wrap;
  justify-content: center;
  gap: 2px 14px;
  max-width: 100%;
}

.getting-started-link {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  min-height: 32px;
  padding: 4px 8px;
  border: 0;
  border-radius: 6px;
  background: transparent;
  color: var(--workbench-guide-ink, #5145c3);
  font: inherit;
  font-size: 13px;
  font-weight: 600;
  cursor: pointer;
}

.getting-started-link:hover {
  background: var(--workbench-guide-hover, #f4f2ff);
}

.getting-started-link:focus-visible {
  outline: 2px solid var(--workbench-guide-ink, #6255d8);
  outline-offset: 2px;
}

.getting-started-link :deep(.anticon) {
  font-size: 11px;
}

.empty-projectless-hint {
  margin: 0 0 10px;
  color: #94a3b8;
  font-size: 12px;
  line-height: 18px;
  text-align: center;
}

.empty-suggestion-list {
  display: grid;
  gap: 14px;
}

.empty-suggestion-list.is-projectless {
  opacity: .45;
  pointer-events: none;
  filter: grayscale(.35);
}

/* ── 统一视觉语言（用户 2026-10-16：区块间的底色/颜色要协调，极简 + 设计感）─────
   只有三个 token：
     · 面        = 白色（页面本来就是白），区块之间不靠底色区分；
     · 描边      = #eef1f6（所有可点块共用一条，圆角 12）；
     · 强调色    = 靛蓝 #6366f1，**只出现在图标与 hover**，不做大色块填充。
   层级靠"有没有描边 + 图标+标题+一句话"表达，不用渐变块、不用灰底卡片套白卡片。 */
.advance-row { display: grid; }

/* 无项目（"不选择项目"）时与上面的依赖项目动作同族置灰（用户 2026-10-19）。 */
.advance-row.is-projectless {
  opacity: .45;
  pointer-events: none;
  filter: grayscale(.35);
}

.advance-button {
  width: 100%;
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 10px 12px;
  border: 1px solid var(--workbench-guide-border, #e2e8ff);
  border-radius: 12px;
  background: #fff;
  text-align: left;
  cursor: pointer;
  transition: background-color .14s ease, border-color .14s ease, transform .14s ease;
}

.advance-button:hover {
  transform: translateY(-1px);
  border-color: rgba(99, 102, 241, .55);
  background: var(--workbench-guide-hover, #f8f9ff);
}

/* 主入口只留"靛蓝四角星 + 略深的字 + 更亮的描边"，不再用渐变实心块（那是页面里最重的一块色）。 */
.advance-icon {
  flex: 0 0 auto;
  display: inline-grid;
  place-items: center;
  color: var(--workbench-guide-ink, #6366f1);
  font-size: 17px;
  line-height: 1;
}

.advance-text {
  flex: 0 0 auto;
  color: #1e293b;
  font-size: 13.5px;
  font-weight: 700;
}

.advance-hint {
  min-width: 0;
  flex: 1;
  overflow: hidden;
  color: var(--workbench-guide-ink, #6366f1);
  font-size: 12px;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.advance-arrow {
  flex: 0 0 auto;
  color: #cbd5e1;
  font-size: 13px;
  transition: color .14s ease, transform .14s ease;
}

.advance-button:hover .advance-arrow {
  color: var(--workbench-guide-ink, #4f46e5);
  transform: translateX(3px);
}

/* ── 分组容器 ───────────────────────────────────────────────── */
.suggestion-group {
  display: grid;
  gap: 6px;
}

/* ── 按依据切入：等宽三格（caption 已按用户要求去掉）───────── */
.angle-card {
  display: grid;
  gap: 8px;
}

.angle-grid {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 8px;
}

/* 等宽三格：图标 + 名称 + 一句"依据"，居中排布；不用按钮描边，靠底色区分 */
.suggestion-chip {
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 5px;
  min-width: 0;
  padding: 11px 8px;
  border: 1px solid #eef1f6;
  border-radius: 10px;
  background: #fff;
  color: #334155;
  text-align: center;
  cursor: pointer;
  transition: background-color .14s ease, border-color .14s ease, color .14s ease, transform .14s ease, box-shadow .14s ease;
}

.suggestion-chip:hover {
  transform: translateY(-1px);
  border-color: var(--workbench-guide-border, #cdd6ff);
  background: var(--workbench-guide-hover, #f8f9ff);
  color: #4338ca;
}

.chip-icon {
  color: var(--workbench-guide-ink, #6366f1);
  font-size: 18px;
  line-height: 1;
}

.chip-copy {
  display: grid;
  gap: 1px;
  min-width: 0;
}

.suggestion-chip strong {
  font-size: 13px;
  font-weight: 640;
  line-height: 1.35;
}

.chip-copy em {
  overflow: hidden;
  color: #94a3b8;
  font-size: 11px;
  font-style: normal;
  line-height: 1.35;
  text-overflow: ellipsis;
  white-space: nowrap;
}

/* ── 轻量条目：图标 + 标题 + 说明（无底色，hover 才浮出浅底）─────
   用户 2026-10-16：原来每条都是灰底块，和上面的白瓷片、靛蓝主入口混在一起显得花；
   现在统一为"无底色 + 白描边体系里最轻的一档"，靠图标与排版区分。 */
.suggestion-links {
  display: grid;
  gap: 2px;
}

.suggestion-link {
  display: flex;
  align-items: center;
  gap: 10px;
  width: 100%;
  padding: 9px 10px;
  border: 1px solid transparent;
  border-radius: 10px;
  background: transparent;
  text-align: left;
  cursor: pointer;
  transition: background-color .14s ease, border-color .14s ease;
}

.suggestion-link:hover {
  border-color: #eef1f6;
  background: #f8fafc;
}

.link-icon {
  flex: 0 0 auto;
  display: inline-grid;
  place-items: center;
  color: var(--workbench-guide-ink, #6366f1);
  font-size: 15px;
  line-height: 1;
}

.link-content {
  min-width: 0;
  flex: 1;
  display: grid;
  gap: 1px;
}

.link-content strong {
  color: #1e293b;
  font-size: 13px;
  font-weight: 640;
}

.link-content em {
  color: #94a3b8;
  font-size: 11.5px;
  font-style: normal;
  line-height: 1.45;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.link-arrow {
  flex: 0 0 auto;
  color: #cbd5e1;
  font-size: 13px;
  transition: color .14s ease, transform .14s ease;
}

.suggestion-link:hover .link-arrow {
  color: var(--workbench-guide-ink, #4f46e5);
  transform: translateX(2px);
}

/* ── 认知轮播：一行高、可上下滚动、多条自动轮播 ───────────────────
   用户 2026-10-16：不再用灰底胶囊（和其它块的底色打架），只留一枚淡图标 + 一行淡文字，
   靠"更小的字号 + 更淡的颜色"表达它是注脚而不是入口。 */
.cognition-ticker {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-top: 12px;
  padding: 0 2px;
  border-top: 1px solid #f1f5f9;
  padding-top: 10px;
  color: #94a3b8;
}

.cognition-icon {
  flex: 0 0 auto;
  color: #c7d2fe;
  font-size: 12px;
}

/* 只显示一行：高度 = 行高，纵向可滚（鼠标滚轮 / 触控板都能翻），条目按行吸附 */
.cognition-scroll {
  flex: 1;
  min-width: 0;
  height: 22px;
  overflow-y: auto;
  scroll-snap-type: y mandatory;
  scrollbar-width: none;
}

.cognition-scroll::-webkit-scrollbar { display: none; }

.cognition-line {
  height: 22px;
  margin: 0;
  overflow: hidden;
  color: #94a3b8;
  font-size: 11.5px;
  line-height: 22px;
  white-space: nowrap;
  text-overflow: ellipsis;
  scroll-snap-align: start;
}

/* 弹框 */
.advance-modal-intro {
  margin: 0 0 12px;
  color: #64748b;
  font-size: 12.5px;
  line-height: 1.6;
}

.advance-options {
  display: grid;
  gap: 8px;
}

.advance-option {
  display: flex;
  align-items: center;
  gap: 10px;
  width: 100%;
  padding: 11px 13px;
  border: 1px solid #e8ecf3;
  border-radius: 12px;
  background: #fff;
  text-align: left;
  cursor: pointer;
  transition: background-color .14s ease, border-color .14s ease, transform .14s ease;
}

.advance-option:hover {
  transform: translateY(-1px);
  border-color: #c7d2fe;
  background: #f7f8ff;
}

.advance-option.recommended {
  border-color: #c7d2fe;
  background: #f5f7ff;
}

.advance-option-main {
  min-width: 0;
  flex: 1;
  display: grid;
  gap: 2px;
}

.advance-option-main strong {
  color: #1e293b;
  font-size: 13.5px;
  font-weight: 680;
}

.advance-option-main em {
  color: #94a3b8;
  font-size: 11.5px;
  font-style: normal;
  line-height: 1.45;
}

.advance-modal-note {
  margin: 14px 0 0;
  color: #94a3b8;
  font-size: 11.5px;
  line-height: 1.6;
}

/* 入场：逐个浮现（保留既有的 reveal 语义） */
.suggestion-reveal {
  opacity: 0;
  transform: translateY(5px);
  animation: empty-suggestion-reveal .34s ease-out forwards;
  animation-delay: var(--suggestion-delay, 0ms);
}

@keyframes empty-suggestion-reveal {
  from { opacity: 0; transform: translateY(5px); }
  to { opacity: 1; transform: translateY(0); }
}

@media (max-width: 720px) {
  .suggestion-chip { height: 34px; padding: 0 12px; font-size: 13px; }
  .advance-hint { display: none; }
}
</style>

.empty-platform-tables {
  list-style: none;
  margin: 6px 0 0;
  padding: 0;
  display: flex;
  flex-wrap: wrap;
  gap: 6px 14px;
  font-size: 12px;
  color: #64748b;
}

.empty-platform-table-name {
  color: #334155;
}

.empty-platform-table-meta {
  margin-left: 4px;
  color: #94a3b8;
}

.empty-platform-table-row {
  display: inline-flex;
  align-items: baseline;
  gap: 6px;
  padding: 0;
  border: 0;
  background: transparent;
  font: inherit;
  color: inherit;
  cursor: pointer;
}

.empty-platform-table-row:hover .empty-platform-table-name {
  color: #1d4ed8;
}

.empty-platform-columns {
  list-style: none;
  margin: 4px 0 0 12px;
  padding: 0;
  display: grid;
  gap: 2px;
  font-size: 12px;
  color: #475569;
}
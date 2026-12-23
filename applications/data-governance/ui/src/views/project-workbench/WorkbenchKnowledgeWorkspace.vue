<script setup>
import { computed, ref, watch } from 'vue'
import { ApartmentOutlined, CommentOutlined, PlusOutlined, QuestionCircleOutlined, UploadOutlined } from '@ant-design/icons-vue'
import WorkbenchCanvasHeader from './components/WorkbenchCanvasHeader.vue'
import WorkbenchKnowledgeFlowCanvas from './WorkbenchKnowledgeFlowCanvas.vue'
import WorkbenchKnowledgeFlowList from './WorkbenchKnowledgeFlowList.vue'
import { useUserStore } from '@/stores/user'
import WorkbenchKnowledgeAssetList from './WorkbenchKnowledgeAssetList.vue'
import WorkbenchKnowledgeQuestionList from './WorkbenchKnowledgeQuestionList.vue'
import WorkbenchSegmentedTabs from './components/WorkbenchSegmentedTabs.vue'
import { t } from '@/i18n'
/**
 * 用户 2026-09-25 拍板：知识资产画布区从「流程画布 / 素材导图 / 文档资料」三分改成
 * **业务流程 / 知识素材 / 业务问题** 三分：
 * - 素材导图（WorkbenchKnowledgeGraph.vue）是纯只读可视化，无任何动作 → 摘掉 TAB（组件保留）；
 * - 文档资料 TAB 就是「资料库」面板同一个组件（且 @open-ai-panel 从未被使用）→ 摘掉 TAB，资料库面板是唯一入口；
 * - 对象/关系/术语/规则 收敛成「知识素材」列表，业务问题单独一 TAB（问题属于知识资产）。
 */
const props = defineProps({
  knowledgeAssets: { type: Object, default: () => ({}) },
  ontologyData: { type: Object, default: () => ({}) },
  focusedAssetType: { type: String, default: '' },
  focusedAssetKey: { type: String, default: '' },
  selectedTreeKey: { type: String, default: '' },
  projectId: { type: Number, default: 0 },
  /**
   * 用户 2026-09-30：外部（本体画布左下角「可回答率」）要能把用户**直接送到某个 TAB**，
   * 例如 `questions`（业务问题）。传值即切换；同一值重复传不会反复重置用户手动切走的 TAB。
   */
  initialView: { type: String, default: '' },
  flowOpenRequest: { type: Object, default: null },
})

const emit = defineEmits([
  'open-detail',
  'flow-saved',
  'create-flow',
  'upload-document',
  'create-extraction',
  'start-interview',
  'open-ai-panel',
  'ai-complete-flow',
  'edit-mode-change',
  'select-node',
  'knowledge-row-action',
  'question-action',
  'open-industry-packs',
  'retry-flows',
  'flow-opened',
])

const flows = computed(() => (Array.isArray(props.knowledgeAssets?.flows) ? props.knowledgeAssets.flows : []))
const knowledgeObjects = computed(() => (Array.isArray(props.knowledgeAssets?.objects) ? props.knowledgeAssets.objects : []))

// 知识资产画布视图（用户 2026-09-25）：业务流程优先，其余两类是清单视图
const activeKnowledgeWorkspaceView = ref('flow')
const selectedFlowId = ref(null)
const userStore = useUserStore()
const defaultListState = () => ({ query: '', status: '', page: 1, pageSize: 10 })
const flowListState = ref(defaultListState())
const listStorageKey = computed(() => `datagov:flow-list:${userStore.userInfo?.id || 'anonymous'}:${props.projectId}`)
const flowsLoading = computed(() => props.knowledgeAssets?.flowsFailed === undefined)
const flowsFailed = computed(() => Boolean(props.knowledgeAssets?.flowsFailed))

watch(listStorageKey, (key) => {
  selectedFlowId.value = null
  try {
    flowListState.value = { ...defaultListState(), ...JSON.parse(sessionStorage.getItem(key)) }
  } catch {
    flowListState.value = defaultListState()
  }
}, { immediate: true, flush: 'sync' })

watch(flowListState, (state) => {
  try {
    sessionStorage.setItem(listStorageKey.value, JSON.stringify(state))
  } catch {
    // 存储不可用时仍保留工作区内的列表状态。
  }
}, { flush: 'sync' })

const questions = computed(() => (Array.isArray(props.knowledgeAssets?.questions) ? props.knowledgeAssets.questions : []))
const assetCount = computed(() => ['objects', 'relations', 'terms', 'rules']
  .reduce((sum, key) => sum + (Array.isArray(props.knowledgeAssets?.[key]) ? props.knowledgeAssets[key].length : 0), 0))
const workspaceSegments = computed(() => ([
  { key: 'flow', label: t('业务流程'), count: flows.value.length, icon: ApartmentOutlined },
  { key: 'assets', label: t('知识素材'), count: assetCount.value },
  { key: 'questions', label: t('业务问题'), count: questions.value.length, icon: QuestionCircleOutlined },
]))

// 用户 2026-09-30：外部要求直达某个 TAB（本体画布左下角「可回答率」→「业务问题」）。
// 放在 `workspaceSegments` **之后**（immediate 会立刻执行，写在前面会命中 const 的 TDZ）。
watch(() => props.initialView, (view) => {
  if (view && workspaceSegments.value.some(seg => seg.key === view)) {
    activeKnowledgeWorkspaceView.value = view
  }
}, { immediate: true })

const selectedFlow = computed(() => flows.value.find(row => String(row.id) === String(selectedFlowId.value)) || null)

function openFlow(id) {
  const matched = flows.value.find(row => String(row.id) === String(id))
  if (!matched) return false
  activeKnowledgeWorkspaceView.value = 'flow'
  selectedFlowId.value = matched.id
  return true
}

watch([() => props.flowOpenRequest, flows], ([request]) => {
  if (request?.projectId === props.projectId && openFlow(request.id)) emit('flow-opened', request)
}, { immediate: true })

watch(() => props.focusedAssetKey, (key) => {
  if (props.focusedAssetType === 'flow') openFlow(key.split(':').at(-1))
}, { immediate: true })

watch(flows, () => {
  if (selectedFlowId.value && !selectedFlow.value && !flowsFailed.value) {
    selectedFlowId.value = flows.value[0]?.id ?? null
    emit('open-detail', null)
  }
})

function showFlowList() {
  selectedFlowId.value = null
  emit('open-detail', null)
}

function switchWorkspaceView(view) {
  if (activeKnowledgeWorkspaceView.value === 'flow' && view !== 'flow' && selectedFlowId.value) showFlowList()
  activeKnowledgeWorkspaceView.value = view
}
const hasAnyKnowledge = computed(() => (
  flows.value.length
  || (props.knowledgeAssets?.objects || []).length
  || (props.knowledgeAssets?.terms || []).length
  || (props.knowledgeAssets?.rules || []).length
  || (props.knowledgeAssets?.relations || []).length
))

const flowOptions = computed(() => flows.value.map(row => ({
  value: row.id,
  label: row.name || row.flow_name || row.title || t('流程 {0}', [row.id]),
})))

function handleFlowSaved() {
  emit('flow-saved')
}

function requestFlowAction(action, flow) {
  if (!flow?.id) return
  emit('knowledge-row-action', action, {
    nodeType: 'knowledge-asset',
    knowledgeAssetType: 'flow',
    key: `knowledge-flows-${flow.id}`,
    title: flow.name || flow.flow_name || flow.title,
    payload: flow,
  })
}
</script>

<template>
  <section
    class="knowledge-workspace"
    data-onboarding="knowledge-workspace"
    data-ai-guide="knowledge-workspace"
  >
    <!-- 视图切换 TAB 栏保持干净：不再重复显示模块名（左侧 rail 与资源 TAB 已标明），TAB 居中；
         流程切换/新建/重命名都收进画布左上角的流程名称块 -->
    <WorkbenchCanvasHeader wrap>
      <template #primary>
        <!-- 三分 TAB（用户 2026-09-25）：分段控件样式与「资料库」来源筛选同一套 -->
        <WorkbenchSegmentedTabs
          :model-value="activeKnowledgeWorkspaceView"
          @update:model-value="switchWorkspaceView"
          :options="workspaceSegments"
          :aria-label="$t('知识资产视图')"
          size="md"
        />
      </template>
    </WorkbenchCanvasHeader>

    <WorkbenchKnowledgeFlowCanvas
      v-if="activeKnowledgeWorkspaceView === 'flow' && selectedFlow"
      class="knowledge-workspace-graph"
      :flow="selectedFlow"
      :flow-options="flowOptions"
      :selected-flow-id="selectedFlowId"
      :knowledge-objects="knowledgeObjects"
      :project-id="projectId"
      @open-detail="payload => emit('open-detail', payload)"
      @flow-saved="handleFlowSaved"
      @ai-complete-flow="payload => emit('ai-complete-flow', payload)"
      @edit-mode-change="payload => emit('edit-mode-change', payload)"
      @switch-flow="value => { selectedFlowId = value }"
      @create-flow="emit('create-flow')"
      @delete-flow="flow => requestFlowAction('delete_knowledge_asset', flow)"
      @back-to-list="showFlowList"
    />

    <div v-else-if="activeKnowledgeWorkspaceView === 'flow' && (flowsLoading || flowsFailed)" class="flow-list-feedback" role="status">
      <a-spin v-if="flowsLoading" :tip="$t('正在加载业务流程')" />
      <template v-else>
        <span>{{ $t('业务流程加载失败') }}</span>
        <a-button @click="emit('retry-flows')">{{ $t('重试') }}</a-button>
      </template>
    </div>

    <WorkbenchKnowledgeFlowList
      v-else-if="activeKnowledgeWorkspaceView === 'flow' && flows.length"
      v-model="flowListState"
      :flows="flows"
      @open="openFlow"
      @create="emit('create-flow')"
      @rename="flow => requestFlowAction('rename_knowledge_flow', flow)"
      @delete="flow => requestFlowAction('delete_knowledge_asset', flow)"
    />

    <WorkbenchKnowledgeAssetList
      v-else-if="activeKnowledgeWorkspaceView === 'assets'"
      class="knowledge-workspace-graph"
      :knowledge-assets="knowledgeAssets"
      :focused-asset-type="focusedAssetType"
      :focused-asset-key="focusedAssetKey"
      @select-node="payload => emit('select-node', payload)"
      @knowledge-row-action="(...args) => emit('knowledge-row-action', ...args)"
      @upload-document="emit('upload-document')"
      @open-industry-packs="emit('open-industry-packs')"
    />

    <WorkbenchKnowledgeQuestionList
      v-else-if="activeKnowledgeWorkspaceView === 'questions'"
      class="knowledge-workspace-graph"
      :questions="questions"
      :selected-key="selectedTreeKey"
      @select-node="payload => emit('select-node', payload)"
      @question-action="(...args) => emit('question-action', ...args)"
    />

    <div
      v-else-if="activeKnowledgeWorkspaceView === 'flow'"
      class="knowledge-workspace-flow-empty"
      aria-labelledby="knowledge-workspace-flow-empty-title"
    >
      <div class="knowledge-workspace-flow-empty__content">
        <div
          class="knowledge-workspace-flow-empty__icon"
          aria-hidden="true"
        >
          <ApartmentOutlined />
        </div>
        <span class="knowledge-workspace-flow-empty__eyebrow">{{ $t('流程画布') }}</span>
        <h2 id="knowledge-workspace-flow-empty-title">{{ $t('还没有业务流程') }}</h2>
        <p class="knowledge-workspace-flow-empty__desc"> {{ $t('把对象、状态和动作串成一条可追踪的业务路径。可以上传业务文档提取流程， 也可以让 AI 引导你逐题梳理业务需求，或手动创建流程。') }} </p>
        <div
          class="knowledge-workspace-flow-empty__preview"
          aria-hidden="true"
        >
          <span>{{ $t('对象') }}</span>
          <i>→</i>
          <span>{{ $t('任务') }}</span>
          <i>→</i>
          <span>{{ $t('状态') }}</span>
        </div>
        <div class="knowledge-workspace-flow-empty__actions">
          <div class="knowledge-workspace-flow-empty__primary-row">
            <a-button
              type="primary"
              size="small"
              @click="emit('start-interview')"
            >
              <CommentOutlined /> {{ $t('让 AI 引导业务梳理访谈') }} </a-button>
          </div>
          <a-button size="small" @click="emit('upload-document')">
            <UploadOutlined /> {{ $t('上传业务文档') }} </a-button>
          <a-button size="small" @click="emit('create-extraction')">
            <UploadOutlined /> {{ $t('从数据来源提取') }} </a-button>
          <a-button size="small" @click="emit('create-flow')">
            <PlusOutlined /> {{ $t('手动创建流程') }} </a-button>
          <a-button
            v-if="hasAnyKnowledge"
            size="small"
            type="text"
            @click="activeKnowledgeWorkspaceView = 'assets'"
          > {{ $t('先看知识素材') }} </a-button>
        </div>
      </div>
    </div>
  </section>
</template>

<style scoped>
.knowledge-workspace {
  position: relative;
  width: 100%;
  height: 100%;
  min-height: 0;
  display: flex;
  flex-direction: column;
  background: #fbfcff;
}

/* 视图 TAB 位于顶栏中部（与本体模型画布顶栏同款样式）：透明胶囊容器 + 居中激活态 */
.knowledge-workspace-view-tabs {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  min-height: 40px;
  padding: 5px 4px;
  border-radius: 8px;
}

.knowledge-workspace-view-tabs button {
  min-width: 96px;
  min-height: 30px;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  gap: 6px;
  padding: 0 12px;
  border: 0;
  border-radius: 8px;
  background: transparent;
  color: #475569;
  cursor: pointer;
  font-size: 13px;
  font-weight: 600;
  white-space: nowrap;
  transition: all .12s;
}

.knowledge-workspace-view-tabs button:hover:not(.active) {
  color: #4f46e5;
  background: #f1f5ff;
}

.knowledge-workspace-view-tabs button.active {
  background: #eef2ff;
  color: #4f46e5;
}

.flow-list-feedback {
  flex: 1;
  display: flex;
  align-items: center;
  justify-content: center;
  gap: 12px;
  color: #475569;
}

.knowledge-workspace-graph {
  position: relative;
  flex: 1;
  min-height: 0;
}

.knowledge-workspace-docs {
  position: relative;
  flex: 1;
  min-height: 0;
}

.knowledge-workspace-flow-empty {
  position: relative;
  flex: 1;
  min-height: 0;
  display: grid;
  place-items: center;
  overflow: auto;
  background-color: #fff;
  background-image: radial-gradient(circle, #e2e8f0 0.8px, transparent 1.2px);
  background-size: 20px 20px;
  text-align: center;
}

.knowledge-workspace-flow-empty__content {
  width: min(100%, 620px);
  min-width: 0;
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 10px;
  padding: 48px 24px 64px;
  box-sizing: border-box;
}

.knowledge-workspace-flow-empty__icon {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 68px;
  height: 68px;
  margin-bottom: 2px;
  border: 1px solid #e0e7ff;
  border-radius: 20px;
  background: #eef2ff;
  color: #4f46e5;
  font-size: 32px;
  box-shadow: 0 8px 24px rgba(79, 70, 229, .10);
}

.knowledge-workspace-flow-empty__eyebrow {
  color: #4f46e5;
  font-size: 12px;
  font-weight: 800;
  letter-spacing: .08em;
}

.knowledge-workspace-flow-empty h2 {
  max-width: 100%;
  margin: 0;
  color: #0f172a;
  font-size: 20px;
  font-weight: 750;
  line-height: 28px;
  overflow-wrap: anywhere;
}

.knowledge-workspace-flow-empty p {
  max-width: 440px;
  margin: 0;
  color: #64748b;
  font-size: 13px;
  line-height: 22px;
  overflow-wrap: anywhere;
}

.knowledge-workspace-flow-empty__preview {
  display: inline-flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: center;
  gap: 8px;
  max-width: 100%;
  margin: 2px 0 4px;
  color: #94a3b8;
  font-size: 11px;
}

.knowledge-workspace-flow-empty__preview span {
  min-width: 48px;
  padding: 5px 10px;
  border: 1px solid #e2e8f0;
  border-radius: 999px;
  background: rgba(255, 255, 255, .82);
  color: #475569;
  font-weight: 700;
}

.knowledge-workspace-flow-empty__preview i {
  color: #a5b4fc;
  font-size: 15px;
  font-style: normal;
}

.knowledge-workspace-flow-empty__actions {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: center;
  gap: 8px;
  margin-top: 4px;
}

.knowledge-workspace-flow-empty__actions :deep(.ant-btn) {
  min-width: 0;
  max-width: 100%;
  min-height: 34px;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  gap: 6px;
  border-radius: 7px;
  padding-inline: 14px;
  white-space: normal;
}

/* 「让 AI 引导业务梳理访谈」单独一行：外层占满整行，按钮本身按内容宽度居中、低调不铺满 */
.knowledge-workspace-flow-empty__actions .knowledge-workspace-flow-empty__primary-row {
  flex: 0 0 100%;
  display: flex;
  justify-content: center;
}
</style>

<template>
  <section class="sync-v2-page">
    <header class="v2-page-head">
      <div class="v2-head-main">
        <a-button type="text" size="small" class="v2-back" @click="go('/start')">← 返回</a-button>
        <div>
          <h2>{{ isSemantic ? '问数语义发布' : '数据发布' }}</h2>
          <p>{{ subtitle }}</p>
        </div>
      </div>
    </header>

    <a-steps :current="current" :items="stepItems" size="small" class="v2-steps" />

    <!-- 第 1 步：选择目标 -->
    <section v-if="current === 0" class="v2-panel">
      <div class="v2-panel-head">
        <h3>{{ isSemantic ? '选择问数系统' : '选择数据目标' }}</h3>
        <span>{{ isSemantic ? 'ontomap / 术语 / 知识只会推送到问数系统' : '数据只会写入所选目标；本体结构可在「数据工具 → 单项同步」单独发布' }}</span>
      </div>
      <div v-if="!isSemantic" class="v2-release-picker">
        <label for="sync-release">本体发布版本</label>
        <a-select id="sync-release" v-model:value="releaseCandidateId" allow-clear
          :options="releaseOptions" :loading="releaseLoading" placeholder="使用最新正式版"
          @change="resetReleaseScope" />
        <span v-if="releaseError">{{ releaseError }} <a-button type="link" size="small" @click="loadReleases">重试</a-button></span>
      </div>
      <a-spin :spinning="targetsLoading">
        <a-empty v-if="!candidateTargets.length" description="还没有可用目标">
          <a-button type="primary" @click="openTargetManager">去添加目标</a-button>
        </a-empty>
        <div v-else class="v2-target-groups">
          <section v-for="group in targetGroups" :key="group.key" class="v2-target-group">
            <h4 v-if="targetGroups.length > 1">{{ group.label }}</h4>
            <div class="v2-target-grid">
              <button
                v-for="target in group.items"
                :key="target.id"
                type="button"
                :aria-haspopup="isTargetBlocked(target) ? 'dialog' : undefined"
                :class="['v2-target-card', { selected: selectedTargetId === target.id, blocked: isTargetBlocked(target) }]"
                @click="isTargetBlocked(target) ? openStructureReview(target) : selectTarget(target)"
              >
                <div class="v2-target-card-top">
                  <strong>{{ target.name || target.target_key || '目标系统' }}</strong>
                  <a-tag :color="targetStatus(target).color">{{ targetStatus(target).label }}</a-tag>
                </div>
                <div class="v2-target-card-meta">
                  <span>{{ targetMeta(target).label }}</span>
                  <span>{{ targetEndpointText(target) }}</span>
                </div>
                <div v-if="isTargetBlocked(target)" class="v2-target-card-blocked">
                  {{ structureHint(target) }}<template v-if="structureById[target.id]?.status === 'upgrade_required' && !structureById[target.id]?.review?.length"> · 可在概览的目标系统中升级</template>
                  <span class="v2-target-card-review-link">查看检查结果 →</span>
                </div>
                <div class="v2-target-card-tags">
                  <a-tag v-if="target.is_primary" color="blue">主目标</a-tag>
                  <a-tag v-if="isDefaultTarget(target)" color="purple">系统默认</a-tag>
                  <a-tag v-if="isSemanticTarget(target) && target.config?.domain_id" color="cyan">
                    业务域 {{ target.config.domain_name || target.config.domain_id }}
                  </a-tag>
                </div>
              </button>
            </div>
          </section>
        </div>
      </a-spin>
    </section>

    <!-- 第 2 步：数据范围 -->
    <section v-else-if="current === 1 && !isSemantic" class="v2-panel">
      <div class="v2-panel-head">
        <h3>选择数据范围</h3>
        <span>对象涉及的关系会自动跟随；这里只同步对象/关系数据，不推送问数语义</span>
      </div>

      <a-alert
        v-if="preflightError && !hasApiDispatchBlocker"
        type="error"
        show-icon
        :message="preflightError"
        class="v2-alert"
      >
        <template #action>
          <a-button v-if="rebuildAction" type="primary" size="small" :loading="preparingRebuild" @click="prepareRebuildTarget">使用独立重建目标</a-button>
          <a-button v-else type="link" size="small" @click="loadPreflight({ initializeSelection: !selectedClasses.length })">重新检查</a-button>
        </template>
      </a-alert>
      <a-alert
        v-else-if="hasApiDispatchBlocker"
        type="warning"
        show-icon
        message="这些对象来自 API 数据来源，需要改用 API 源同步"
        description="API 表必须先确定读取时间窗口、游标和目标库，普通对象/关系数据发布不能直接读取它们。"
        class="v2-alert"
      >
        <template #action>
          <a-button type="primary" size="small" @click="go('/api-sources')">去 API 源同步</a-button>
        </template>
      </a-alert>
      <div v-if="groupedBlockers.length && !hasApiDispatchBlocker" class="v2-blocker-list">
        <article v-for="(blocker, index) in groupedBlockers" :key="index" class="v2-blocker">
          <strong>
            {{ blocker.text }}
            <a-tag v-if="blocker.count > 1" color="error">{{ blocker.count }} 项</a-tag>
          </strong>
          <span v-if="blocker.recommendation">{{ blocker.recommendation }}</span>
          <em v-if="blocker.examples.length">示例：{{ blocker.examples.join('、') }}</em>
        </article>
      </div>

      <a-spin :spinning="preflightLoading">
        <template v-if="classes.length">
          <div class="v2-scope-toolbar">
            <div class="v2-scope-count">
              <strong>{{ selectedClasses.length }}</strong> / {{ classes.length }} 个对象
              <span>约 {{ selectedRowTotal }} 行 · {{ selectedRelationSummary }}</span>
            </div>
            <div class="v2-scope-actions">
              <a-button size="small" @click="selectAllClasses">全选</a-button>
              <a-button size="small" @click="selectedClasses = []">清空</a-button>
            </div>
          </div>
          <p class="v2-scope-hint">仅同步所选对象及所选对象之间的关系；跨范围关系会跳过，不会自动读取未选择的来源。</p>
          <div class="v2-class-list">
            <label
              v-for="item in classes"
              :key="item.class_name"
              :class="['v2-class-row', { disabled: item.syncable === false }]"
            >
              <a-checkbox
                :checked="isClassChecked(item.class_name)"
                :disabled="item.syncable === false"
                @change="event => toggleClass(item.class_name, event.target.checked)"
              />
              <span class="v2-class-name">
                <strong>{{ item.class_alias || item.class_name }}</strong>
                <em>{{ item.class_name }}</em>
              </span>
              <span class="v2-class-meta">
                {{ item.row_count ?? 0 }} 行
                <template v-if="item.relation_count">· {{ item.relation_count }} 个关系定义</template>
              </span>
              <a-tag v-if="item.syncable === false" color="default">不可同步</a-tag>
            </label>
          </div>

          <div class="v2-run-mode">
            <span>同步方式</span>
            <a-radio-group v-model:value="syncMode" size="small">
              <a-radio-button value="auto">自动（推荐）</a-radio-button>
              <a-radio-button value="full">全量</a-radio-button>
            </a-radio-group>
            <em>自动模式优先使用可用增量，无增量基线时执行全量</em>
          </div>
        </template>
        <a-empty v-else-if="!preflightLoading && !preflightError" description="暂无可同步对象" />
      </a-spin>
    </section>

    <!-- 第 2 步：语义内容 -->
    <section v-else-if="current === 1 && isSemantic" class="v2-panel">
      <div class="v2-panel-head">
        <h3>选择语义内容</h3>
        <span>本次只推送问数语义，不写业务数据；数据发布请使用「数据发布」</span>
      </div>

      <div class="v2-semantic-options">
        <label
          v-for="option in semanticOptions"
          :key="option.key"
          :class="['v2-semantic-option', { selected: semanticSteps.includes(option.key) }]"
        >
          <a-checkbox
            :checked="semanticSteps.includes(option.key)"
            @change="event => toggleSemanticStep(option.key, event.target.checked)"
          />
          <span>
            <strong>{{ option.label }}</strong>
            <em>{{ option.description }}</em>
          </span>
        </label>
      </div>

      <div v-if="semanticSteps.includes('jsonrule')" class="v2-jsonrule-source">
        <div class="v2-jsonrule-source-head">
          <span>问数查询的数据来源</span>
          <em>{{ selectedJsonRuleFormatDescription }}</em>
        </div>
        <a-radio-group v-model:value="selectedJsonRuleFormat" size="small">
          <a-radio-button
            v-if="hasSqlDataBackend"
            value="passthrough"
          >
            数据库直连
          </a-radio-button>
          <a-radio-button
            v-if="hasGraphDataBackend"
            value="standard"
          >
            M3 / ONN 图谱
          </a-radio-button>
        </a-radio-group>
      </div>

      <div class="v2-target-summary">
        <span>推送目标</span>
        <strong>{{ selectedTarget?.name || '-' }}</strong>
        <em>{{ semanticsTargetLabel(selectedTarget) }}</em>
      </div>

      <a-alert
        v-if="preflightError"
        type="error"
        show-icon
        :message="preflightError"
        class="v2-alert"
      >
        <template #action>
          <a-button type="link" size="small" @click="loadPreflight">重新检查</a-button>
        </template>
      </a-alert>
      <div v-if="groupedBlockers.length" class="v2-blocker-list">
        <article v-for="(blocker, index) in groupedBlockers" :key="index" class="v2-blocker">
          <strong>
            {{ blocker.text }}
            <a-tag v-if="blocker.count > 1" color="error">{{ blocker.count }} 项</a-tag>
          </strong>
          <span v-if="blocker.recommendation">{{ blocker.recommendation }}</span>
          <em v-if="blocker.examples.length">示例：{{ blocker.examples.join('、') }}</em>
        </article>
      </div>
    </section>

    <!-- 第 3 步：检查 -->
    <section v-else-if="current === 2" class="v2-panel">
      <div class="v2-panel-head">
        <h3>检查并执行</h3>
        <div class="v2-preflight-meta">
          <span v-if="preflightLoading" role="status">正在检查当前同步范围…</span>
          <span v-else-if="preflightCheckedAt">检查于 {{ preflightCheckedAt }}</span>
          <a-button size="small" :loading="preflightLoading" :disabled="starting" @click="loadPreflight()">重新检查</a-button>
        </div>
      </div>

      <div class="v2-review-grid">
        <article v-if="!isSemantic" class="v2-review-card">
          <span>本体发布版本</span>
          <strong>{{ preflight?.ontology_version || releaseOptions.find(option => option.value === releaseCandidateId)?.label || '使用最新正式版' }}</strong>
          <em>同步预检以本体正式版和当前来源状态为准</em>
        </article>
        <article class="v2-review-card">
          <span>目标</span>
          <strong>{{ selectedTarget?.name || '-' }}</strong>
          <em>{{ targetMeta(selectedTarget).label }} · {{ targetEndpointText(selectedTarget) }}</em>
        </article>
        <article class="v2-review-card">
          <span>{{ isSemantic ? '语义内容' : '数据范围' }}</span>
          <strong v-if="isSemantic">{{ semanticSteps.map(step => stepLabel(step)).join(' / ') }}</strong>
          <strong v-else>已选 {{ selectedClasses.length }} 个对象</strong>
          <em v-if="isSemantic">{{ semanticsTargetLabel(selectedTarget) }}</em>
          <em v-else-if="preflight && checkedScopeKey === scopeKey() && !preflightLoading">可执行 {{ preflight.data_scope?.effective_selected_classes?.length || 0 }} 个对象</em>
        </article>
        <article class="v2-review-card">
          <span>{{ isSemantic ? '发布方式' : '同步方式' }}</span>
          <strong>{{ isSemantic ? '更新问数配置' : (syncMode === 'full' ? '全量' : '自动') }}</strong>
          <em>{{ isSemantic ? '仅更新所选语义内容，不写业务数据' : '自动优先增量，无增量基线时全量' }}</em>
        </article>
      </div>

      <div v-if="!isSemantic && preflight?.mapping_work_estimate?.status === 'estimated'" class="v2-compat">
        <h4>本次数据处理量</h4>
        <p>预计读取 {{ preflight.mapping_work_estimate.estimated_source_rows?.toLocaleString() ?? '待确定' }} 行，覆盖 {{ preflight.mapping_work_estimate.scan_count }} 个扫描范围。</p>
        <p>映射涉及 {{ preflight.mapping_work_estimate.model_group_count }} 个模型抽取组，预计产生 {{ preflight.mapping_work_estimate.estimated_object_candidates?.toLocaleString() ?? '待确定' }} 个去重前的候选对象。</p>
        <p>首次抽取按无缓存估算 {{ preflight.mapping_work_estimate.estimated_cold_model_calls?.toLocaleString() ?? '待确定' }} 次模型调用，未计重试。若所需结果全部可复用，模型调用为 0 次。</p>
        <p v-if="preflight.mapping_work_estimate.prepared_result_versions">本次读取 {{ preflight.mapping_work_estimate.prepared_result_versions }} 份已冻结的抽取结果。</p>
        <p v-if="preflight.mapping_work_estimate.prepared_results_without_fingerprint">{{ preflight.mapping_work_estimate.prepared_results_without_fingerprint }} 个历史抽取来源缺少结果指纹，版本数待确认。</p>
        <p v-if="preflight.mapping_work_estimate.estimated_relations === null">关系数量随连接键匹配情况变化，执行时显示实际生成和写入数量。</p>
      </div>

      <div v-if="isSemantic" class="v2-compat">
        <h4>问数接口兼容性</h4>
        <ul>
          <li>目标形态：{{ selectedTarget?.config?.business_access_mode || 'auto' }}</li>
          <li>业务域：{{ selectedTarget?.config?.domain_id ? (selectedTarget.config.domain_name || selectedTarget.config.domain_id) : '未显式绑定；按系统默认目标自动建域/复用' }}</li>
          <li>ontomap 口径：{{ selectedJsonRuleFormatLabel }}</li>
          <li>术语形态：由后端按问数接口版本自动探测（旧版 /bussinessterm，4.0 业务知识标签）</li>
        </ul>
      </div>

      <a-alert
        v-if="preflightError"
        type="error"
        show-icon
        :message="preflightError"
        class="v2-alert"
      >
        <template #action>
          <a-button type="link" size="small" @click="loadPreflight">重新检查</a-button>
        </template>
      </a-alert>

      <div v-if="groupedBlockers.length" class="v2-blocker-list">
        <h4>发布前阻断（{{ preflightBlockers.length }} 项 / {{ groupedBlockers.length }} 类）</h4>
        <article v-for="(blocker, index) in groupedBlockers" :key="index" class="v2-blocker">
          <strong>
            {{ blocker.text }}
            <a-tag v-if="blocker.count > 1" color="error">{{ blocker.count }} 项</a-tag>
          </strong>
          <span v-if="blocker.recommendation">{{ blocker.recommendation }}</span>
          <em v-if="blocker.examples.length">示例：{{ blocker.examples.join('、') }}</em>
        </article>
      </div>
      <div v-if="preflightWarnings.length" class="v2-warning-list">
        <h4>提醒（{{ preflightWarnings.length }}）</h4>
        <article v-for="(warning, index) in preflightWarnings" :key="index" class="v2-warning">
          {{ warning.message || warning.reason || warning.code }}
        </article>
      </div>

      <div class="v2-start-row">
        <a-button @click="current = 1">返回修改</a-button>
        <a-button
          type="primary"
          :loading="starting"
          :disabled="!canStart"
          @click="startRun"
        >
          开始同步
        </a-button>
      </div>
    </section>

    <!-- 第 4 步：结果 -->
    <section v-else class="v2-panel">
      <div class="v2-panel-head">
        <h3>同步结果</h3>
        <span>{{ run?.run_code || '' }}</span>
      </div>

      <div>
        <div class="v2-result-head">
          <a-tag :color="runStatusMeta(run?.status, run || {}).color" class="v2-result-status">
            {{ runStatusMeta(run?.status, run || {}).label || '等待中' }}
          </a-tag>
          <strong>{{ resultTitle }}</strong>
            <span v-if="resultPercent !== null">{{ !isSemantic && isRunning ? '总进度（估算）' : '总进度' }} {{ resultPercent }}%</span>
        </div>
        <a-progress
          v-if="resultPercent !== null"
          :percent="resultPercent"
          :status="run?.status === 'failed' ? 'exception' : undefined"
          size="small"
        />

        <div class="v2-result-counts">
          <div><span>对象</span><strong>{{ counts.objects ?? '待核对' }}</strong></div>
          <div><span>关系</span><strong>{{ counts.relations ?? '待核对' }}</strong></div>
          <div><span>语义资产</span><strong>{{ counts.published }}</strong></div>
          <div><span>记录问题（次）</span><strong>{{ counts.failures }}</strong></div>
          <div v-if="run?.source_issue_rows != null"><span>受影响的来源行</span><strong>{{ run.source_issue_rows.toLocaleString() }}</strong></div>
          <div v-if="run?.target_failed_rows != null"><span>目标写入失败</span><strong>{{ run.target_failed_rows.toLocaleString() }}</strong></div>
          <div v-if="Object.keys(run?.absent_objects || {}).length"><span>尚未产生的对象</span><strong>{{ Object.entries(run.absent_objects).map(([name, count]) => name + ' ' + count.toLocaleString()).join(' · ') }}</strong></div>
        </div>

        <template v-for="step in run?.steps || []" :key="step.step_key">
          <SyncErrorDetail v-if="step.error_message && step.error_message !== run.error_message"
            :text="step.error_message" title="执行错误" />
        </template>

        <SyncProgressDetail :project-id="projectId" :run="run" :scope="resultScope" :default-open="true" />

        <SyncErrorDetail :text="run?.error_message || ''" :default-open="true" />
        <p v-if="progressRefreshFailed" role="status">进度刷新暂时失败，正在重试。</p>
      </div>

      <div class="v2-start-row">
        <a-button @click="resetRun">再同步一次</a-button>
        <a-button v-if="isRunning" danger :loading="cancelling" @click="cancelRun">取消运行</a-button>
        <a-button type="primary" @click="goRuns">查看同步任务</a-button>
      </div>
    </section>

    <footer v-if="current < 3" class="v2-wizard-footer">
      <a-button v-if="current > 0" @click="current = current - 1">上一步</a-button>
      <a-button
        v-if="current < 2"
        type="primary"
        :loading="preflightLoading"
        :disabled="current === 0 ? !selectedTargetId : (isSemantic ? !semanticSteps.length : !selectedClasses.length)"
        @click="nextStep"
      >
        下一步
      </a-button>
    </footer>

    <TargetStructureReviewModal
      :open="structureReviewOpen"
      :target="structureReviewTarget || {}"
      :report="structureReviewReport"
      :loading="structureReviewLoading"
      @close="structureReviewOpen = false"
      @recheck="recheckStructureReview"
    />
  </section>
</template>

<script setup>
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import SyncProgressDetail from './SyncProgressDetail.vue'
import SyncErrorDetail from '@/components/sync/SyncErrorDetail.vue'
import TargetStructureReviewModal from './TargetStructureReviewModal.vue'
import { message } from 'ant-design-vue'
import { useProjectStore } from '@/stores/project'
import api from '@/api'
import { countSelectedRelationshipDefinitions } from '@/utils/syncSelectionSummary.js'
import { syncOverviewPercent } from '@/utils/syncProgress.js'
import {
  blockerText,
  extractBlockers,
  isDataTarget,
  isDefaultTarget,
  isGraphTarget,
  isSemanticTarget,
  runCounts,
  runStatusMeta,
  semanticsTargetLabel,
  stepLabel,
  targetEndpointText,
  targetMeta,
  targetStatus,
  unwrap,
} from './v2Utils.js'

const props = defineProps({
  mode: { type: String, default: 'data' },
})

const route = useRoute()
const router = useRouter()
const projectStore = useProjectStore()
const projectId = computed(() => Number(projectStore.currentProjectId || 0) || null)
const isSemantic = computed(() => props.mode === 'semantic')

const current = ref(0)
const targets = ref([])
const targetsLoading = ref(false)
const selectedTargetId = ref(null)
const selectedTarget = computed(() => targets.value.find(item => item.id === selectedTargetId.value) || null)

const releaseCandidateId = ref(null)
const releaseOptions = ref([])
const releaseLoading = ref(false)
const releaseError = ref('')

function resetReleaseScope() {
  preflightGeneration++
  preflightLoading.value = false
  preflightCheckedAt.value = ''
  checkedScopeKey.value = ''
  rebuildAction.value = null
  selectedClasses.value = []
  preflight.value = null
  preflightError.value = ''
  preflightBlockers.value = []
}

async function loadReleases() {
  const project = projectId.value
  if (!project || isSemantic.value) return
  releaseLoading.value = true
  releaseError.value = ''
  try {
    const models = unwrap(await api.ontology.listModels(project, {}, { silentError: true }))
    const groups = await Promise.all((models.items || models).map(async model => {
      const candidates = unwrap(await api.ontology.listReleaseCandidates(project, model.id))
      return (candidates.items || candidates)
        .filter(row => ['published', 'superseded'].includes(row.status) && (row.published?.at || row.published_at))
        .map(row => ({ value: row.id, label: `${model.name || model.namespace} · ${row.version}` }))
    }))
    if (projectId.value === project) releaseOptions.value = groups.flat()
  } catch {
    if (projectId.value === project) releaseError.value = '正式版列表读取失败。'
  } finally {
    if (projectId.value === project) releaseLoading.value = false
  }
}

const preflight = ref(null)
const preflightCheckedAt = ref('')
let preflightGeneration = 0
const preflightLoading = ref(false)
const preflightError = ref('')
const rebuildAction = ref(null)
const preparingRebuild = ref(false)
const rebuildNamespace = ref(null)
const preflightBlockers = ref([])
const selectedClasses = ref([])
const syncMode = ref('auto')
const semanticSteps = ref(['jsonrule', 'term', 'knowledge'])
const selectedJsonRuleFormat = ref('standard')
const starting = ref(false)
const cancelling = ref(false)
const run = ref(null)
const progressRefreshFailed = ref(false)
let pollTimer = null
let pollGeneration = 0

const semanticOptions = [
  { key: 'jsonrule', label: 'ontomap', description: '把本体映射成问数 ontomap，整份替换并回读校验' },
  { key: 'term', label: '业务术语', description: '推送项目业务术语；4.0 会自动转换为业务知识标签' },
  { key: 'knowledge', label: '业务知识', description: '推送项目业务知识（规则/口径）到问数系统' },
]

const sqlDataBackendTargets = computed(() => targets.value.filter(item => (
  isDataTarget(item) && targetMeta(item).group === 'database'
)))
const graphDataBackendTargets = computed(() => targets.value.filter(isGraphTarget))
const hasSqlDataBackend = computed(() => sqlDataBackendTargets.value.length > 0)
const hasGraphDataBackend = computed(() => graphDataBackendTargets.value.length > 0)
const selectedJsonRuleFormatLabel = computed(() => (
  selectedJsonRuleFormat.value === 'passthrough'
    ? '数据库直连（物理表名）'
    : 'M3 / ONN 图谱（命名空间类路径）'
))
const selectedJsonRuleFormatDescription = computed(() => {
  if (selectedJsonRuleFormat.value === 'passthrough') {
    const names = sqlDataBackendTargets.value.map(item => item.name || item.target_key).filter(Boolean)
    return names.length
      ? `问数直接查询：${names.join('、')}；ontomap 使用 department 这类物理表名和字段。`
      : 'ontomap 使用数据库物理表名、字段和外键，不添加 M3 命名空间前缀。'
  }
  const names = graphDataBackendTargets.value.map(item => item.name || item.target_key).filter(Boolean)
  return names.length
    ? `问数查询 M3：${names.join('、')}；ontomap 使用 /命名空间/类名 路径。`
    : 'ontomap 使用 M3/ONN 的命名空间类路径与图谱关系。'
})

const subtitle = computed(() => (
  isSemantic.value
    ? '把 ontomap / 业务术语 / 业务知识推送到问数系统；不写业务数据。'
    : '把对象与关系数据写入数据库或 ONN / M3 目标；不推送问数语义。'
))

const stepItems = computed(() => (
  isSemantic.value
    ? [{ title: '选择问数系统' }, { title: '选择语义内容' }, { title: '检查并执行' }, { title: '同步结果' }]
    : [{ title: '选择目标' }, { title: '选择数据范围' }, { title: '检查并执行' }, { title: '同步结果' }]
))

const candidateTargets = computed(() => (
  targets.value
    .filter(item => (isSemantic.value ? isSemanticTarget(item) : isDataTarget(item)))
    .sort((left, right) => Number(Boolean(right.is_primary)) - Number(Boolean(left.is_primary)))
))

const targetGroups = computed(() => {
  if (isSemantic.value) return [{ key: 'semantic', label: '问数系统', items: candidateTargets.value }]
  const graph = candidateTargets.value.filter(isGraphTarget)
  const database = candidateTargets.value.filter(item => !isGraphTarget(item) && targetMeta(item).group === 'database')
  const plugin = candidateTargets.value.filter(item => !isGraphTarget(item) && targetMeta(item).group === 'plugin')
  return [
    { key: 'graph', label: 'ONN / M3 图谱目标', items: graph },
    { key: 'database', label: '数据库目标', items: database },
    { key: 'plugin', label: '扩展目标插件', items: plugin },
  ].filter(group => group.items.length)
})

const classes = computed(() => {
  const items = preflight.value?.data_scope?.classes
  return Array.isArray(items) ? items.filter(item => item.class_name) : []
})
const selectedRowTotal = computed(() => classes.value
  .filter(item => isClassChecked(item.class_name))
  .reduce((total, item) => total + Number(item.row_count || 0), 0))
const selectedRelationTotal = computed(() => countSelectedRelationshipDefinitions(classes.value, selectedClasses.value))
const resultScope = computed(() => isSemantic.value ? [] : classes.value.filter(item => isClassChecked(item.class_name)))
const selectedRelationSummary = computed(() => selectedRelationTotal.value === null
  ? '关系数量待核对'
  : `${selectedRelationTotal.value} 个关系定义`)
const preflightWarnings = computed(() => !preflightLoading.value && Array.isArray(preflight.value?.warnings)
  ? preflight.value.warnings : [])
const hasApiDispatchBlocker = computed(() => preflightBlockers.value.some(blocker => (
  ['api_source_dispatch_key_required', 'api_source_requires_dispatch_channel']
    .includes(String(blocker?.code || '').trim().toLowerCase())
)))
const groupedBlockers = computed(() => {
  const groups = new Map()
  for (const blocker of preflightBlockers.value) {
    const text = blockerText(blocker)
    const current = groups.get(text) || {
      text,
      count: 0,
      recommendation: blocker.recommendation || '',
      examples: [],
    }
    current.count += 1
    if (!current.recommendation && blocker.recommendation) current.recommendation = blocker.recommendation
    const example = blocker.mapping_definition_id || blocker.class_name || blocker.target || ''
    if (example && current.examples.length < 3 && !current.examples.includes(example)) {
      current.examples.push(example)
    }
    groups.set(text, current)
  }
  return [...groups.values()]
})
const counts = computed(() => runCounts(run.value || {}))
const resultPercent = computed(() => isSemantic.value ? Number(run.value?.progress_percent || 0) : syncOverviewPercent(run.value))
const isRunning = computed(() => ['pending', 'running'].includes(String(run.value?.status || '').toLowerCase()))
const checkedScopeKey = ref('')
const scopeKey = () => JSON.stringify([projectId.value, buildPayload()])
const canStart = computed(() => Boolean(
  selectedTarget.value
  && preflight.value
  && checkedScopeKey.value === scopeKey()
  && !preflightLoading.value
  && !preflightError.value
  && !preflightBlockers.value.length
  && !starting.value
  && (isSemantic.value ? semanticSteps.value.length > 0 : (preflight.value.data_scope?.effective_selected_classes || []).length > 0)
))
const resultTitle = computed(() => {
  if (!run.value) return '正在创建运行'
  const status = String(run.value.status || '').toLowerCase()
  if (status === 'completed') return '同步成功'
  if (status === 'partially_completed') return '部分完成'
  if (status === 'failed') return '同步失败'
  if (status === 'cancelled') return '已取消'
  return '同步进行中'
})

function openTargetManager() {
  // 目标系统没有独立页面：回概览并展开内嵌的目标区块。
  router.push({ path: '/start', query: { ...route.query, manage_targets: '1' } }).catch(() => {})
}

function go(path) {
  router.push({ path, query: { ...route.query } }).catch(() => {})
}

function selectTarget(target) {
  if (isTargetBlocked(target)) {
    message.warning(structureHint(target))
    return
  }
  selectedTargetId.value = target.id
  resetReleaseScope()
}

function isClassChecked(className) {
  return selectedClasses.value.includes(className)
}

function toggleClass(className, checked) {
  const set = new Set(selectedClasses.value)
  if (checked) set.add(className)
  else set.delete(className)
  selectedClasses.value = [...set]
}

function selectAllClasses() {
  selectedClasses.value = classes.value.map(item => item.class_name)
}

function toggleSemanticStep(key, checked) {
  const set = new Set(semanticSteps.value)
  if (checked) set.add(key)
  else set.delete(key)
  semanticSteps.value = [...set]
}

function buildPayload() {
  const steps = isSemantic.value ? [...semanticSteps.value] : ['data']
  return {
    ...(!isSemantic.value && releaseCandidateId.value ? { release_candidate_id: releaseCandidateId.value } : {}),
    sync_mode: syncMode.value,
    steps,
    run_mode: 'selected',
    target_id: selectedTargetId.value,
    ...(rebuildNamespace.value?.target === selectedTargetId.value ? { namespace_id: rebuildNamespace.value.id } : {}),
    ...(isSemantic.value && semanticSteps.value.includes('jsonrule')
      ? { jsonrule_format: selectedJsonRuleFormat.value }
      : {}),
    selected_classes: isSemantic.value ? [] : [...selectedClasses.value],
    include_related_classes: false,
    class_row_limits: {},
    issue_handling: {},
  }
}

async function loadTargets() {
  const project = projectId.value
  if (!project) return
  targetsLoading.value = true
  try {
    const payload = unwrap(await api.application.getTargets(project))
    if (project !== projectId.value) return
    const items = Array.isArray(payload?.items) ? payload.items : (Array.isArray(payload) ? payload : [])
    targets.value = items
    initializeJsonRuleFormat()
    const wanted = Number(route.query.target || 0)
    const pool = items.filter(item => (isSemantic.value ? isSemanticTarget(item) : isDataTarget(item)))
    const preferred = wanted ? pool.find(item => item.id === wanted) : pool.find(item => item.is_primary) || pool[0]
    selectedTargetId.value = preferred?.id ?? null
    if (wanted && !preferred) message.warning('所选目标已失效，请重新选择同步目标')
    loadStructures()
  } catch (err) {
    message.error(err?.message || '目标系统加载失败')
  } finally {
    targetsLoading.value = false
  }
}

// 目标结构预检：结构没就绪的数据库目标不能选，避免点完才开始报错。
const structureById = ref({})
const structureLoadingById = ref({})
const blockedStatuses = new Set(['upgrade_required', 'manual_review'])

function isDatabaseTarget(target) {
  return ['postgresql', 'mysql', 'dm'].includes(String(target?.target_type || '').toLowerCase())
}

function isTargetBlocked(target) {
  return isDatabaseTarget(target) && blockedStatuses.has(structureById.value[target.id]?.status)
}

function structureHint(target) {
  return structureById.value[target.id]?.hint || '目标结构未就绪'
}

const structureReviewOpen = ref(false)
const structureReviewTarget = ref(null)
const structureReviewReport = ref({})
const structureReviewLoading = ref(false)

function openStructureReview(target) {
  structureReviewTarget.value = target
  structureReviewReport.value = structureById.value[target.id] || {}
  structureReviewOpen.value = true
}

async function recheckStructureReview() {
  if (!structureReviewTarget.value) return
  structureReviewLoading.value = true
  try {
    const report = unwrap(await api.application.targetStructurePreflight(
      projectId.value,
      structureReviewTarget.value.id,
      true,
    ))
    structureReviewReport.value = report || {}
    structureById.value = { ...structureById.value, [structureReviewTarget.value.id]: report || null }
  } catch (err) {
    message.error(err?.message || '重新检测失败')
  } finally {
    structureReviewLoading.value = false
  }
}

async function loadStructures() {
  const rows = targets.value.filter(isDatabaseTarget)
  await Promise.all(rows.map(async (target) => {
    structureLoadingById.value = { ...structureLoadingById.value, [target.id]: true }
    try {
      const report = unwrap(await api.application.targetStructurePreflight(projectId.value, target.id))
      structureById.value = { ...structureById.value, [target.id]: report || null }
    } catch {
      structureById.value = { ...structureById.value, [target.id]: null }
    } finally {
      structureLoadingById.value = { ...structureLoadingById.value, [target.id]: false }
    }
  }))
  // Never silently substitute another destination for an explicit selection.
  if (selectedTarget.value && isTargetBlocked(selectedTarget.value)) {
    const pool = targets.value.filter(item => (isSemantic.value ? isSemanticTarget(item) : isDataTarget(item)))
    const fallback = route.query.target ? null : pool.find(item => !isTargetBlocked(item))
    selectedTargetId.value = fallback ? fallback.id : null
  }
}

function initializeJsonRuleFormat() {
  if (!isSemantic.value) return
  const requested = String(route.query.jsonrule_format || '').trim().toLowerCase()
  if (requested === 'standard' || requested === 'passthrough') {
    selectedJsonRuleFormat.value = requested
    return
  }
  // 问数通常查询已经同步好的 PostgreSQL/MySQL 数据目标。只要项目存在数据库
  // 数据目标，默认用物理表口径；M3/ONN 图谱仍可在上方显式切换。
  selectedJsonRuleFormat.value = hasSqlDataBackend.value ? 'passthrough' : 'standard'
}

async function prepareRebuildTarget() {
  const action = rebuildAction.value
  if (!action || preparingRebuild.value) return
  const project = projectId.value
  if (action.target_id !== selectedTargetId.value) return
  preparingRebuild.value = true
  try {
    const result = unwrap(await api.application.prepareRebuildTarget(project, action.target_id, action.release_candidate_id))
    if (project !== projectId.value || rebuildAction.value !== action || current.value !== 1) return
    const payload = unwrap(await api.application.getTargets(project))
    if (project !== projectId.value || rebuildAction.value !== action || current.value !== 1) return
    targets.value = payload?.items || payload || []
    const target = targets.value.find(item => item.id === result.target_id)
    if (!target) throw new Error('重建目标未出现在当前项目，请重新检查。')
    releaseCandidateId.value = action.release_candidate_id
    selectTarget(target)
    rebuildNamespace.value = result.namespace_id ? {target: target.id, id: result.namespace_id} : null
    syncMode.value = 'full'
    await loadPreflight({ initializeSelection: true })
  } catch (err) {
    message.error(err?.message || '准备重建目标失败')
  } finally {
    preparingRebuild.value = false
  }
}

async function loadPreflight({ initializeSelection = false } = {}) {
  if (!projectId.value || !selectedTargetId.value) return
  const generation = ++preflightGeneration
  const project = projectId.value
  const request = buildPayload()
  const isCurrent = () => generation === preflightGeneration && project === projectId.value
    && JSON.stringify(request) === JSON.stringify(buildPayload())
  preflightCheckedAt.value = ''
  preflightLoading.value = true
  rebuildAction.value = null
  preflightError.value = ''
  preflightBlockers.value = []
  try {
    const payload = await api.application.preflightOnnSyncRun(project, request)
    if (!isCurrent()) return
    preflight.value = unwrap(payload) || null
    preflightCheckedAt.value = new Date().toLocaleTimeString('zh-CN')
    if (initializeSelection && !isSemantic.value) {
      selectedClasses.value = classes.value.filter(item => item.syncable !== false).map(item => item.class_name)
    }
    checkedScopeKey.value = JSON.stringify([project, request])
  } catch (err) {
    if (!isCurrent()) return
    preflight.value = null
    preflightError.value = err?.message || '发布前检查未通过'
    rebuildAction.value = ['postgresql_rebuild_target_required', 'isolated_target_required'].includes(err?.apiDetail?.code) ? err.apiDetail : null
    preflightBlockers.value = extractBlockers(err)
  } finally {
    if (generation === preflightGeneration) preflightLoading.value = false
  }
}

async function nextStep() {
  if (current.value === 0) {
    if (!selectedTargetId.value) return
    current.value = 1
    await loadPreflight({ initializeSelection: !preflight.value })
    return
  }
  if (current.value === 1) {
    current.value = 2
    await loadPreflight()
  }
}

async function startRun() {
  if (!projectId.value || !canStart.value) return
  starting.value = true
  try {
    const request = buildPayload()
    if (!isSemantic.value && preflight.value.release_candidate_id) {
      request.release_candidate_id = preflight.value.release_candidate_id
    }
    const payload = await api.application.createOnnSyncRun(projectId.value, request)
    const created = unwrap(payload) || null
    if (created?.status === 'skipped') {
      message.info(created.message || '当前范围没有可同步的数据')
      return
    }
    if (!created?.id) throw new Error('运行创建失败')
    run.value = created
    current.value = 3
    startPolling(created.id)
  } catch (err) {
    message.error(err?.message || '同步启动失败')
  } finally {
    starting.value = false
  }
}

function startPolling(runId) {
  stopPolling()
  progressRefreshFailed.value = false
  const generation = pollGeneration
  const tick = async () => {
    try {
      const payload = unwrap(await api.application.getOnnSyncRun(projectId.value, runId, { silentError: true }))
      if (generation !== pollGeneration) return
      if (payload) run.value = payload
      progressRefreshFailed.value = false
    } catch {
      if (generation !== pollGeneration) return
      progressRefreshFailed.value = true
    }
    if (isRunning.value) pollTimer = window.setTimeout(tick, 3000)
  }
  tick()
}

function stopPolling() {
  pollGeneration++
  if (pollTimer) {
    window.clearTimeout(pollTimer)
    pollTimer = null
  }
}

async function cancelRun() {
  if (!run.value?.id) return
  cancelling.value = true
  try {
    await api.application.cancelOnnSyncRun(projectId.value, run.value.id)
    message.success('已请求取消')
  } catch (err) {
    message.error(err?.message || '取消失败')
  } finally {
    cancelling.value = false
  }
}

function resetRun() {
  stopPolling()
  run.value = null
  progressRefreshFailed.value = false
  current.value = 2
  void loadPreflight()
}

function goRuns() {
  const query = { ...route.query }
  if (run.value?.id) query.run = String(run.value.id)
  router.push({ path: '/runs', query }).catch(() => {})
}

onMounted(() => {
  loadTargets()
  loadReleases()
})
watch(projectId, () => {
  resetReleaseScope()
  stopPolling()
  current.value = 0
  run.value = null
  targets.value = []
  selectedTargetId.value = null
  releaseCandidateId.value = null
  releaseOptions.value = []
  void loadTargets()
  void loadReleases()
})
onBeforeUnmount(() => {
  preflightGeneration++
  stopPolling()
})
</script>

<style scoped>
.sync-v2-page {
  display: flex;
  flex-direction: column;
  gap: 14px;
}
.v2-page-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  flex-wrap: wrap;
}
.v2-head-main {
  display: flex;
  align-items: flex-start;
  gap: 6px;
}
.v2-back {
  margin-top: 2px;
  color: #64748b;
}
.v2-page-head h2 {
  margin: 0;
  font-size: 20px;
  color: #111827;
}
.v2-page-head p {
  margin: 6px 0 0;
  color: #64748b;
  font-size: 13px;
}
.v2-steps {
  padding: 14px 20px;
  background: #fff;
  border: 1px solid #e8ecf3;
  border-radius: 14px;
}
.v2-panel {
  padding: 20px;
  background: #fff;
  border: 1px solid #e8ecf3;
  border-radius: 14px;
  min-height: 260px;
}
.v2-panel-head {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 12px;
  margin-bottom: 14px;
}
.v2-preflight-meta { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
.v2-release-picker { display: grid; gap: 6px; max-width: 420px; margin-bottom: 16px; }
.v2-panel-head h3 {
  margin: 0;
  font-size: 15px;
  color: #111827;
}
.v2-panel-head span {
  color: #94a3b8;
  font-size: 12px;
}
.v2-alert {
  margin: 10px 0;
}
.v2-target-groups {
  display: flex;
  flex-direction: column;
  gap: 16px;
}
.v2-target-group h4 {
  margin: 0 0 8px;
  font-size: 12px;
  color: #64748b;
  font-weight: 600;
}
.v2-target-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(280px, 1fr));
  gap: 10px;
}
.v2-target-card {
  display: flex;
  flex-direction: column;
  gap: 8px;
  padding: 14px;
  text-align: left;
  background: #fff;
  border: 1px solid #e2e8f0;
  border-radius: 12px;
  cursor: pointer;
  transition: all 0.16s ease;
}
.v2-target-card:hover {
  border-color: #c7d2fe;
  box-shadow: 0 4px 14px rgba(79, 70, 229, 0.06);
}
.v2-target-card.selected {
  border-color: #4f46e5;
  box-shadow: 0 0 0 2px rgba(79, 70, 229, 0.12);
}
.v2-target-card.blocked {
  cursor: not-allowed;
  opacity: 0.62;
  background: #fffbf5;
  border-color: #fde68a;
}
.v2-target-card-review-link { display: inline-block; margin-top: 4px; color: #b45309; font-weight: 600; }
.v2-target-card-blocked {
  margin-top: 6px;
  color: #b45309;
  font-size: 11px;
  line-height: 1.45;
}
.v2-target-card-top {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}
.v2-target-card-top strong {
  font-size: 13px;
  color: #111827;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.v2-target-card-meta {
  display: flex;
  gap: 10px;
  color: #64748b;
  font-size: 12px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.v2-target-card-tags {
  display: flex;
  flex-wrap: wrap;
  gap: 4px;
}
.v2-blocker-list {
  display: flex;
  flex-direction: column;
  gap: 8px;
  margin: 12px 0;
}
.v2-blocker {
  display: flex;
  flex-direction: column;
  gap: 3px;
  padding: 10px 12px;
  border-radius: 10px;
  background: #fff1f2;
}
.v2-blocker strong {
  display: flex;
  align-items: center;
  gap: 6px;
  color: #9f1239;
  font-size: 12px;
  font-weight: 600;
}
.v2-blocker span {
  color: #be123c;
  font-size: 12px;
}
.v2-blocker em {
  font-style: normal;
  color: #9f1239;
  opacity: 0.78;
  font-size: 11px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.v2-warning-list {
  margin: 10px 0;
}
.v2-warning-list h4 {
  margin: 0 0 6px;
  font-size: 12px;
  color: #92400e;
}
.v2-warning {
  padding: 8px 10px;
  margin-bottom: 6px;
  border-radius: 8px;
  background: #fffbeb;
  color: #92400e;
  font-size: 12px;
}
.v2-scope-toolbar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  margin-bottom: 10px;
}
.v2-scope-count {
  color: #64748b;
  font-size: 12px;
}
.v2-scope-count strong {
  color: #111827;
  font-size: 16px;
}
.v2-scope-count span {
  margin-left: 8px;
}
.v2-scope-actions {
  display: flex;
  gap: 6px;
}
.v2-class-list {
  display: flex;
  flex-direction: column;
  border: 1px solid #eef2f7;
  border-radius: 10px;
  overflow: hidden;
}
.v2-class-row {
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 10px 12px;
  border-bottom: 1px solid #f1f5f9;
  cursor: pointer;
}
.v2-class-row:last-child {
  border-bottom: none;
}
.v2-class-row:hover {
  background: #fafbff;
}
.v2-class-row.disabled {
  opacity: 0.55;
  cursor: not-allowed;
}
.v2-class-name {
  display: flex;
  flex-direction: column;
  min-width: 0;
  flex: 1;
}
.v2-class-name strong {
  font-size: 13px;
  color: #111827;
}
.v2-class-name em {
  font-style: normal;
  font-size: 11px;
  color: #94a3b8;
}
.v2-class-meta {
  color: #64748b;
  font-size: 12px;
  white-space: nowrap;
}
.v2-run-mode {
  display: flex;
  align-items: center;
  gap: 10px;
  margin-top: 14px;
  padding-top: 12px;
  border-top: 1px solid #f1f5f9;
}
.v2-run-mode > span {
  color: #334155;
  font-size: 12px;
}
.v2-run-mode em {
  font-style: normal;
  color: #94a3b8;
  font-size: 12px;
}
.v2-semantic-options {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(260px, 1fr));
  gap: 10px;
}
.v2-semantic-option {
  display: flex;
  align-items: flex-start;
  gap: 10px;
  padding: 14px;
  border: 1px solid #e2e8f0;
  border-radius: 12px;
  cursor: pointer;
}
.v2-semantic-option.selected {
  border-color: #4f46e5;
  background: #f8f9ff;
}
.v2-semantic-option span {
  display: flex;
  flex-direction: column;
  gap: 3px;
}
.v2-semantic-option strong {
  font-size: 13px;
  color: #111827;
}
.v2-semantic-option em {
  font-style: normal;
  color: #64748b;
  font-size: 12px;
  line-height: 1.6;
}
.v2-jsonrule-source {
  display: grid;
  gap: 9px;
  margin-top: 14px;
  padding: 12px 14px;
  border: 1px solid #e2e8f0;
  border-radius: 10px;
  background: #fff;
}
.v2-jsonrule-source-head {
  display: flex;
  align-items: baseline;
  flex-wrap: wrap;
  gap: 8px;
}
.v2-jsonrule-source-head span {
  color: #334155;
  font-size: 13px;
  font-weight: 600;
}
.v2-jsonrule-source-head em {
  color: #64748b;
  font-size: 12px;
  font-style: normal;
  line-height: 1.6;
}
.v2-target-summary {
  display: flex;
  align-items: baseline;
  gap: 10px;
  margin-top: 14px;
  padding: 12px 14px;
  border-radius: 10px;
  background: #f8fafc;
}
.v2-target-summary span {
  color: #94a3b8;
  font-size: 12px;
}
.v2-target-summary strong {
  color: #111827;
  font-size: 13px;
}
.v2-target-summary em {
  font-style: normal;
  color: #64748b;
  font-size: 12px;
}
.v2-review-grid {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 10px;
}
.v2-review-card {
  display: flex;
  flex-direction: column;
  gap: 3px;
  padding: 14px;
  border-radius: 12px;
  background: #f8fafc;
  min-width: 0;
}
.v2-review-card span {
  color: #94a3b8;
  font-size: 11px;
}
.v2-review-card strong {
  color: #111827;
  font-size: 13px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.v2-review-card em {
  font-style: normal;
  color: #64748b;
  font-size: 12px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.v2-compat {
  margin-top: 14px;
  padding: 14px;
  border-radius: 12px;
  background: #f8fafc;
}
.v2-compat h4 {
  margin: 0 0 8px;
  font-size: 12px;
  color: #334155;
}
.v2-compat ul {
  margin: 0;
  padding-left: 18px;
  color: #64748b;
  font-size: 12px;
  line-height: 1.8;
}
.v2-start-row {
  display: flex;
  justify-content: flex-end;
  gap: 10px;
  margin-top: 16px;
}
.v2-wizard-footer {
  display: flex;
  justify-content: flex-end;
  gap: 10px;
}
.v2-result-head {
  display: flex;
  align-items: center;
  gap: 10px;
  margin-bottom: 10px;
}
.v2-result-status {
  margin: 0;
}
.v2-result-head strong {
  font-size: 15px;
  color: #111827;
}
.v2-result-head span {
  margin-left: auto;
  color: #64748b;
  font-size: 13px;
}
.v2-result-counts {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 10px;
  margin: 14px 0;
}
.v2-result-counts div {
  display: flex;
  flex-direction: column;
  gap: 2px;
  padding: 12px 14px;
  border-radius: 10px;
  background: #f8fafc;
}
.v2-result-counts span {
  color: #94a3b8;
  font-size: 11px;
}
.v2-result-counts strong {
  color: #111827;
  font-size: 18px;
}
.v2-step-list {
  display: flex;
  flex-direction: column;
  border: 1px solid #eef2f7;
  border-radius: 10px;
  overflow: hidden;
}
.v2-step-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  padding: 10px 12px;
  border-bottom: 1px solid #f1f5f9;
}
.v2-step-row:last-child {
  border-bottom: none;
}
.v2-step-row div {
  min-width: 0;
  display: flex;
  flex-direction: column;
  gap: 2px;
}
.v2-step-row strong {
  font-size: 12px;
  color: #111827;
}
@media (max-width: 900px) {
  .v2-review-grid,
  .v2-result-counts {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
}
</style>

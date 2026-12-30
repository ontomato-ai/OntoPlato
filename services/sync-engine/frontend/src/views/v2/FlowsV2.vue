<template>
  <section class="sync-v2-page flows-page">
    <header class="v2-page-head">
      <div>
        <h2>同步编排</h2>
        <p>脚本是可复用步骤，流程是可运行对象；执行记录、版本和计划都在这里。</p>
      </div>
      <a-space wrap>
        <a-tooltip title="完整讲解：是什么、何时用、节点原理、常见问题">
          <a-button size="small" @click="guideOpen = true">使用说明</a-button>
        </a-tooltip>
        <a-tooltip title="重新读取脚本、流程、执行记录和定时计划">
          <a-button size="small" :loading="loading" @click="load">刷新</a-button>
        </a-tooltip>
        <a-tooltip title="比较同一个脚本/流程的前后版本">
          <a-button size="small" :disabled="!canCompareAssets" @click="openCompare()">版本对比</a-button>
        </a-tooltip>
        <a-tooltip v-if="assets.length" title="发布一个可复用脚本版本；脚本不会自动运行，要放进流程才会执行">
          <a-button size="small" :disabled="!canCreate" @click="createScript">新建脚本</a-button>
        </a-tooltip>
        <a-tooltip v-if="assets.length" title="把脚本、条件、汇总串成可运行流程">
          <a-button type="primary" size="small" :disabled="!canCreate || !canStartFlow" @click="createFlow">
            新建流程
          </a-button>
        </a-tooltip>
      </a-space>
    </header>

    <a-alert v-if="error" type="error" show-icon :message="error" class="flows-alert">
      <template #action>
        <a-button type="link" size="small" @click="load">重试</a-button>
      </template>
    </a-alert>
    <a-alert
      v-if="!canControl"
      type="warning"
      show-icon
      class="flows-alert"
      message="当前账号不是超级管理员，自定义流程为只读；脚本发布与运行仅超级管理员可操作。"
    />
    <a-alert
      v-if="overviewReady && !pluginInstalled"
      type="warning"
      show-icon
      class="flows-alert"
      message="还没有安装 DAG 脚本执行插件：请到系统设置 → 插件管理 → 数据同步扩展插件上传并启用。内置同步不受影响。"
    />
    <a-alert
      v-else-if="overviewReady && !pluginEnabled"
      type="warning"
      show-icon
      class="flows-alert"
      message="DAG 插件已安装但未启用：请到插件管理启用；内置同步不受影响。"
    />
    <a-alert
      v-if="lineageRequiresReview"
      type="warning"
      show-icon
      class="flows-alert"
      message="血缘已变化：旧脚本可能需要适配并发布新版本；已开始的运行仍绑定原快照。"
    >
      <template #action>
        <a-button type="link" size="small" @click="openLineage">查看血缘变化</a-button>
      </template>
    </a-alert>

    <section class="flows-context-bar">
      <a-tooltip title="脚本与 DAG 运行能力是否启用">
        <div class="flows-context-item">
          <span class="flows-context-dot" :class="{ 'is-ok': pluginEnabled }" />
          <span>插件</span>
          <strong v-if="!overviewReady">读取中</strong>
          <strong v-else>{{ pluginEnabled ? '已启用' : (pluginInstalled ? '未启用' : '未安装') }}</strong>
        </div>
      </a-tooltip>
      <a-tooltip title="真正领取并执行脚本/流程任务的 worker；离线时任务会排队等待">
        <div class="flows-context-item">
          <span>执行器</span>
          <strong>{{ overviewReady ? `${workers.length} 个在线` : '读取中' }}</strong>
        </div>
      </a-tooltip>
      <a-tooltip title="流程中的脚本连接可引用的目标系统数量">
        <div class="flows-context-item">
          <span>目标</span>
          <strong>{{ targets.length }} 个</strong>
        </div>
      </a-tooltip>
      <a-tooltip title="执行器当前实际可运行的脚本语言">
        <div class="flows-context-item flows-context-langs">
          <div class="flows-lang-row">
            <a-tag
              v-for="(capability, language) in languageCapabilities"
              :key="language"
              :color="capability.available ? 'success' : 'default'"
            >
              {{ language }}
            </a-tag>
            <span v-if="!Object.keys(languageCapabilities).length" class="flows-muted">
              {{ overviewReady ? '无执行器能力' : '读取中' }}
            </span>
          </div>
        </div>
      </a-tooltip>
      <a-tooltip v-if="assets.length" title="把同步编排需求填入主工作台 AI 对话框；AI 会读取当前项目目标和执行器上下文">
        <a-button type="primary" ghost size="small" class="flows-ai-button" @click="openAiDevelopment">
          用 AI 开发
        </a-button>
      </a-tooltip>
      <a-button type="link" size="small" class="flows-context-guide" @click="guideOpen = true">
        使用说明与原理 →
      </a-button>
    </section>

    <div v-if="!assets.length" class="flows-start">
      <section class="flows-ai-entry">
        <div class="flows-ai-entry-copy">
          <span class="flows-ai-entry-badge">AI 开发</span>
          <strong>也可以直接让 AI 帮你写脚本、编流程</strong>
          <p>描述数据来源、转换要求和目标，AI 会读取当前目标系统与执行器上下文；生成后仍需你确认发布。比如“把 PostgreSQL 客户表按编号去重后写回”或“检查流程为什么失败”。</p>
        </div>
        <a-button type="primary" @click="openAiDevelopment">去 AI 对话框</a-button>
      </section>
      <div class="flows-start-head">
        <strong>先决定从哪开始</strong>
        <span>两个入口不是同一件事：先有可复用步骤，才能编排可运行流程。</span>
      </div>
      <div class="flows-start-grid">
        <article class="flows-start-card">
          <div class="flows-start-card-label">脚本</div>
          <h3>新建脚本</h3>
          <p>需要自定义清洗、转换、外部调用时，先发布一个脚本版本。</p>
          <ul>
            <li>脚本是“可复用步骤”，发布后不会自己运行</li>
            <li>可以被流程引用，也可以单独试运行</li>
            <li>支持 AI 生成草稿、手动编写、上传文件</li>
          </ul>
          <a-button type="primary" :disabled="!canCreate" @click="createScript">新建脚本</a-button>
        </article>
        <article class="flows-start-card is-secondary">
          <div class="flows-start-card-label">流程</div>
          <h3>新建流程</h3>
          <p>把脚本、条件、汇总按顺序串起来，形成可运行对象。</p>
          <ul>
            <li>只有流程能正式运行、定时计划和看执行进度</li>
            <li>标准同步是独立完整管道，请从「概览」的数据发布运行，不混进流程</li>
            <li>发布后先连接校验，通过再运行</li>
          </ul>
          <a-button :disabled="!canCreate || !canStartFlow" @click="createFlow">新建流程</a-button>
          <span v-if="!canStartFlow" class="flows-start-hint">先发布一个可用脚本，才能编排流程</span>
        </article>
      </div>
      <div class="flows-start-path">
        <span>推荐路径</span>
        <b>新建脚本</b><i>→</i><b>验证并发布</b><i>→</i><b>新建流程</b><i>→</i><b>连接校验</b><i>→</i><b>正式运行</b>
      </div>
    </div>

    <template v-else>
      <nav class="flows-tabs" aria-label="同步编排视图">
        <button
          v-for="tab in tabs"
          :key="tab.key"
          type="button"
          :class="{ active: activeTab === tab.key }"
          :title="tabHint(tab.key)"
          @click="activeTab = tab.key"
        >
          {{ tab.label }}
          <span>{{ tab.count }}</span>
        </button>
      </nav>
      <p class="flows-tab-hint">{{ activeTabHint }}</p>

      <section v-if="activeTab === 'flows'" class="flows-list">
        <a-empty v-if="!dags.length" description="还没有流程。先创建脚本，再把脚本节点编进流程。">
          <a-button type="primary" :disabled="!canCreate || !canStartFlow" @click="createFlow">
            新建流程
          </a-button>
        </a-empty>
        <article v-for="asset in dags" :key="asset.id" class="flows-card">
          <div class="flows-card-main">
            <div class="flows-card-title">
              <strong>{{ asset.name || '未命名流程' }}</strong>
              <a-tag :color="assetStatus(asset.status).color">{{ assetStatus(asset.status).label }}</a-tag>
            </div>
            <div class="flows-card-meta">
              <span>版本 v{{ versionLabel(asset) }}</span>
              <span>{{ formatTime(asset.created_at) }}</span>
              <span v-if="asset.error_message" class="flows-card-error">{{ asset.error_message }}</span>
            </div>
            <p v-if="asset.change_note" class="flows-version-note">{{ asset.change_note }}</p>
          </div>
          <div class="flows-card-actions">
            <a-button type="primary" size="small" :disabled="!canCreate" @click="requestRunDag(asset, false)">运行</a-button>
            <a-button size="small" :disabled="!canCreate" @click="requestRunDag(asset, true)">校验连接</a-button>
            <a-button size="small" :disabled="!canCreate" @click="editDag(asset)">编辑流程</a-button>
            <a-button size="small" :disabled="!canCreate" @click="updateFlowScripts(asset)">更新脚本版本</a-button>
            <a-button v-if="canCompareAsset(asset)" type="text" size="small" @click="openCompare(asset)">对比</a-button>
            <a-popconfirm
              title="删除该流程的全部版本、定时计划和历史运行记录？已写入目标系统的数据不会删除。"
              ok-text="删除流程"
              cancel-text="取消"
              @confirm="deleteFlow(asset)"
            >
              <a-button size="small" danger :loading="deletingDagId === asset.id">删除</a-button>
            </a-popconfirm>
          </div>
        </article>
      </section>

      <section v-else-if="activeTab === 'scripts'" class="flows-list">
        <article v-for="asset in scripts" :key="asset.id" class="flows-card">
          <div class="flows-card-main">
            <div class="flows-card-title">
              <strong>{{ asset.name || '未命名脚本' }}</strong>
              <a-tag :color="assetStatus(asset.status).color">{{ assetStatus(asset.status).label }}</a-tag>
              <a-tag :color="originMeta(asset.origin).color">{{ originMeta(asset.origin).label }}</a-tag>
            </div>
            <div class="flows-card-meta">
              <span>版本 v{{ versionLabel(asset) }}</span>
              <span v-if="asset.lineage_checksum">血缘快照 {{ shortSnapshot(asset.lineage_checksum) }}</span>
              <span v-if="asset.target_count">目标连接 {{ asset.target_count }} 个</span>
              <span>{{ formatTime(asset.created_at) }}</span>
              <span v-if="asset.error_message" class="flows-card-error">{{ asset.error_message }}</span>
            </div>
            <p v-if="asset.change_note" class="flows-version-note">{{ asset.change_note }}</p>
          </div>
          <div class="flows-card-actions">
            <a-button
              type="primary"
              size="small"
              :disabled="!canCreate || asset.status !== 'ready'"
              @click="createFlowFromScript(asset)"
            >
              用此脚本建流程
            </a-button>
            <a-button size="small" :disabled="!canCreate" @click="editScript(asset)">编辑版本</a-button>
            <a-button size="small" :loading="testingScriptId === asset.id" :disabled="!canCreate || asset.status !== 'ready'" @click="testRunScript(asset)">试运行</a-button>
            <a-button v-if="canCompareAsset(asset)" type="text" size="small" @click="openCompare(asset)">对比</a-button>
            <a-popconfirm
              title="删除该脚本的全部版本及构建/试运行记录？仍被流程引用时不能删除。"
              ok-text="删除脚本"
              cancel-text="取消"
              @confirm="deleteScriptAsset(asset)"
            >
              <a-button size="small" danger :loading="deletingScriptId === asset.id">删除</a-button>
            </a-popconfirm>
          </div>
        </article>
      </section>

      <section v-else-if="activeTab === 'runs'" class="flows-list">
        <a-empty v-if="!tasks.length" description="还没有执行记录。发布流程后先做一次连接校验。" />
        <article v-for="task in tasks" :key="task.id" class="flows-card">
          <div class="flows-card-main">
            <div class="flows-card-title">
              <strong>{{ taskKindLabel(task.kind) }}</strong>
              <a-tag :color="runStatusMeta(task.status).color">{{ runStatusMeta(task.status).label }}</a-tag>
            </div>
            <div class="flows-card-meta">
              <span>{{ task.id }}</span>
              <span>{{ formatTime(task.created_at) }}</span>
              <span v-if="task.error_message" class="flows-card-error">{{ task.error_message }}</span>
            </div>
          </div>
          <div class="flows-card-actions">
            <a-button size="small" @click="openRun(task.id)">详情 / 日志</a-button>
            <a-button
              v-if="['queued', 'running'].includes(String(task.status))"
              size="small"
              danger
              :disabled="!canControl"
              @click="openRun(task.id)"
            >
              取消
            </a-button>
          </div>
        </article>
      </section>

      <section v-else-if="activeTab === 'versions'" class="flows-list">
        <a-empty v-if="!assets.length" description="还没有脚本或流程版本。" />
        <article v-for="asset in assets" :key="asset.id" class="flows-card">
          <div class="flows-card-main">
            <div class="flows-card-title">
              <strong>{{ asset.name || (asset.kind === 'dag' ? '未命名流程' : '未命名脚本') }}</strong>
              <a-tag>v{{ versionLabel(asset) }}</a-tag>
              <a-tag>{{ asset.kind === 'dag' ? '流程' : '脚本' }}</a-tag>
              <a-tag :color="assetStatus(asset.status).color">{{ assetStatus(asset.status).label }}</a-tag>
              <a-tag :color="originMeta(asset.origin).color">{{ originMeta(asset.origin).label }}</a-tag>
            </div>
            <div class="flows-card-meta">
              <span>发布 ID {{ shortId(asset.id) }}</span>
              <span v-if="asset.lineage_checksum">血缘快照 {{ shortSnapshot(asset.lineage_checksum) }}</span>
              <span v-if="asset.target_count">目标连接 {{ asset.target_count }} 个</span>
              <span>{{ formatTime(asset.created_at) }}</span>
            </div>
            <p v-if="asset.change_note" class="flows-version-note">{{ asset.change_note }}</p>
          </div>
          <div class="flows-card-actions">
            <a-button v-if="canCompareAsset(asset)" size="small" @click="openCompare(asset)">对比版本</a-button>
          </div>
        </article>
      </section>

      <section v-else class="flows-list">
        <div class="flows-list-head">
          <strong>定时计划</strong>
          <a-button size="small" disabled>新建计划</a-button>
        </div>
        <a-alert
          v-if="scheduleError"
          type="info"
          show-icon
          class="flows-alert"
          :message="scheduleError"
        />
        <a-empty v-if="!schedules.length" description="还没有定时计划。选择已发布流程后创建计划，后台会按间隔自动运行。" />
        <article v-for="item in schedules" :key="item.id" class="flows-card">
          <div class="flows-card-main">
            <div class="flows-card-title">
              <strong>{{ item.name || item.dag_name || item.id }}</strong>
              <a-tag :color="item.enabled ? 'success' : 'default'">{{ item.enabled ? '启用' : '停用' }}</a-tag>
            </div>
            <div class="flows-card-meta">
              <span>{{ item.dag_name || item.asset_id }}</span>
              <span>每 {{ formatInterval(item.interval_seconds) }}</span>
              <span>下次 {{ formatScheduleTime(item.next_run_at) }}</span>
              <span v-if="item.last_error" class="flows-card-error">{{ item.last_error }}</span>
            </div>
          </div>
          <div class="flows-card-actions">
            <a-switch
              size="small"
              :checked="item.enabled"
              @change="checked => toggleSchedule(item, checked)"
            />
            <a-button size="small" :disabled="!item.enabled" @click="runScheduleNow(item)">立即运行</a-button>
          </div>
        </article>
      </section>
    </template>

    <ScriptEditorDrawer
      v-model:open="scriptOpen"
      :project-id="projectId"
      :targets="dataTargets"
      :languages="availableLanguages"
      :initial-asset="editingScript"
      :lineage-checksum="overview.lineage?.checksum || ''"
      @saved="onScriptSaved"
    />
    <DagEditorModal
      v-model:open="dagOpen"
      :project-id="projectId"
      :scripts="scripts"
      :initial-asset="editingDag"
      :initial-script-id="initialScriptId"
      :auto-latest-scripts="autoLatestScripts"
      @saved="onDagSaved"
    />
    <ExecutionRunDrawer
      v-model:open="runOpen"
      :project-id="projectId"
      :run-id="currentRunId"
      @refresh="load"
    />
    <FlowGuideDrawer v-model:open="guideOpen" @start-flow="createFlow" />

    <a-modal
      v-model:open="lineageOpen"
      title="血缘变化"
      width="760px"
      :footer="null"
    >
      <div class="lineage-summary">
        <div><span>变化前</span><strong>{{ shortSnapshot(effectiveLineageImpact.previous_checksum) || '未记录' }}</strong></div>
        <div><span>当前快照</span><strong>{{ shortSnapshot(effectiveLineageImpact.current_checksum || overview.lineage?.checksum) || '未记录' }}</strong></div>
        <div><span>事实版本</span><strong>{{ overview.lineage?.revision ?? '-' }}</strong></div>
      </div>
      <a-alert
        type="warning"
        show-icon
        :message="lineageReviewMessage"
        class="lineage-alert"
      />
      <div class="lineage-update-steps">
        <strong>版本更新路径</strong>
        <span>1. 打开并适配旧脚本，发布新的脚本版本</span>
        <span>2. 编辑使用该脚本的流程，替换为新脚本版本</span>
        <span>3. 发布新的流程版本，再重新执行连接校验或运行</span>
      </div>
      <div class="lineage-block">
        <h4>变化的血缘分区</h4>
        <a-space v-if="lineageChangedSections.length" wrap>
          <a-tag v-for="section in lineageChangedSections" :key="section.key" color="orange">
            {{ section.label }}
          </a-tag>
          <a-tag v-if="effectiveLineageImpact.semantics_changed" color="purple">业务术语 / 知识</a-tag>
        </a-space>
        <p v-else class="lineage-muted">当前没有可列出的分区差异；运行被拦截时请以运行详情中的影响项为准。</p>
      </div>
      <div class="lineage-block">
        <h4>具体变化</h4>
        <div v-if="lineageChanges.length" class="lineage-change-list">
          <div v-for="item in lineageChanges" :key="`${item.ref}-${item.change}`" class="lineage-change-row">
            <a-tag :color="lineageChangeTone(item.change)">{{ lineageChangeLabel(item.change) }}</a-tag>
            <code>{{ lineageRefLabel(item.ref) }}</code>
          </div>
        </div>
        <p v-else class="lineage-muted">没有可展开的对象、关系、来源或映射差异。</p>
      </div>
      <div class="lineage-block">
        <h4>仍绑定旧快照的脚本 / 流程</h4>
        <div v-if="staleLineageAssets.length" class="lineage-assets">
          <div v-for="asset in staleLineageAssets" :key="asset.id" class="lineage-asset-row">
            <div>
              <strong>{{ asset.name || asset.id }}</strong>
              <span>{{ asset.kind === 'dag' ? '流程' : '脚本' }} · v{{ asset.version_no || 1 }} · 旧快照 {{ shortSnapshot(asset.lineage_checksum) || '未记录' }}</span>
            </div>
            <a-button size="small" @click="editLineageAsset(asset)">发布新脚本版本</a-button>
          </div>
        </div>
        <p v-else class="lineage-muted">没有检测到仍绑定旧快照的资产。</p>
      </div>
    </a-modal>

    <a-modal
      v-model:open="runInputOpen"
      :title="runInputDryRun ? '连接校验输入' : '流程运行输入'"
      ok-text="开始执行"
      cancel-text="取消"
      :confirm-loading="runInputStarting"
      @ok="confirmRunDag"
    >
      <p class="lineage-muted">这里填写传给所有脚本 stdin 的 inputs JSON。例如：<code>{{ '{"app_key":"...","sign":"..."}' }}</code>。不要在对话中粘贴长期凭据。</p>
      <a-textarea v-model:value="runInputText" :rows="8" spellcheck="false" />
    </a-modal>

    <a-modal
      v-model:open="compareOpen"
      title="版本对比"
      width="900px"
      :footer="null"
      @cancel="compareDiff = ''"
    >
      <div class="compare-toolbar">
        <a-select v-model:value="compareBefore" :options="compareOptions" placeholder="旧版本" style="width: 300px" show-search option-filter-prop="label" />
        <span>→</span>
        <a-select v-model:value="compareAfter" :options="compareOptions" placeholder="新版本" style="width: 300px" show-search option-filter-prop="label" />
        <a-button type="primary" :loading="compareLoading" :disabled="!compareBefore || !compareAfter" @click="runCompare">
          对比
        </a-button>
      </div>
      <p class="compare-hint">只能比较同一个脚本/流程的不同版本；跨类型或跨资产不提供对比。</p>
      <pre v-if="compareDiff" class="compare-diff">{{ compareDiff }}</pre>
      <a-empty v-else description="选择两个版本后查看差异" />
    </a-modal>

    <a-modal
      v-model:open="scheduleOpen"
      title="新建定时计划"
      ok-text="创建计划"
      :confirm-loading="scheduleSaving"
      @ok="createSchedule"
    >
      <a-form layout="vertical">
        <a-form-item label="流程" required>
          <a-select v-model:value="scheduleForm.flowId" :options="flowOptions" placeholder="选择已发布流程" show-search option-filter-prop="label" />
        </a-form-item>
        <a-form-item label="计划名称">
          <a-input v-model:value="scheduleForm.name" placeholder="例如：每小时运行一次" maxlength="100" />
        </a-form-item>
        <a-form-item label="执行间隔（分钟）">
          <a-input-number v-model:value="scheduleForm.intervalMinutes" :min="1" :max="43200" style="width: 100%" />
        </a-form-item>
      </a-form>
    </a-modal>
  </section>
</template>

<script setup>
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { message, Modal } from 'ant-design-vue'
import { useProjectStore } from '@/stores/project'
import { usePluginPermissionStore } from '@/stores/pluginPermission'
import api from '@/api'
import { scriptExecution } from '@/api'
import { formatTime, runStatusMeta, unwrap } from './v2Utils.js'
import ScriptEditorDrawer from './ScriptEditorDrawer.vue'
import DagEditorModal from './DagEditorModal.vue'
import ExecutionRunDrawer from './ExecutionRunDrawer.vue'
import FlowGuideDrawer from './FlowGuideDrawer.vue'

const router = useRouter()
const route = useRoute()
const projectStore = useProjectStore()
const permissionStore = usePluginPermissionStore()
const projectId = computed(() => Number(projectStore.currentProjectId || 0) || null)

const loading = ref(false)
const error = ref('')
const overview = ref({})
const overviewReady = ref(false)
const assets = ref([])
const tasks = ref([])
const targets = ref([])
const schedules = ref([])
const scheduleError = ref('')
const scheduleOpen = ref(false)
const scheduleSaving = ref(false)
const scheduleForm = ref({ flowId: '', name: '', intervalMinutes: 60 })
const activeTab = ref('flows')
const guideOpen = ref(false)
const lineageOpen = ref(false)
const runLineageImpact = ref(null)

const scriptOpen = ref(false)
const editingScript = ref(null)
const dagOpen = ref(false)
const editingDag = ref(null)
const initialScriptId = ref('')
const autoLatestScripts = ref(false)
const deletingDagId = ref('')
const deletingScriptId = ref('')
const runInputOpen = ref(false)
const runInputText = ref('{}')
const runInputDryRun = ref(false)
const runInputAsset = ref(null)
const runInputStarting = ref(false)
const runOpen = ref(false)
const currentRunId = ref('')
const testingScriptId = ref('')

const compareOpen = ref(false)
const compareBefore = ref(undefined)
const compareAfter = ref(undefined)
const compareLoading = ref(false)
const compareDiff = ref('')
const comparePool = ref([])

let pollTimer = null

const pluginEnabled = computed(() => Boolean(overview.value?.plugin_enabled))
const pluginInstalled = computed(() => Boolean(overview.value?.plugin_installed))
const workers = computed(() => (Array.isArray(overview.value?.workers) ? overview.value.workers : []))
const languageCapabilities = computed(() => {
  const first = workers.value[0]
  return first?.capabilities && typeof first.capabilities === 'object' ? first.capabilities : {}
})
const availableLanguages = computed(() => {
  const entries = Object.entries(languageCapabilities.value)
    .filter(([, capability]) => capability?.available)
    .map(([language]) => language)
  return entries.length ? entries : ['python', 'java', 'javascript']
})
const canControl = computed(() => {
  const snapshot = permissionStore.snapshot
  return !snapshot || snapshot.current_user?.is_superuser === true
})
const canCreate = computed(() => canControl.value && overviewReady.value && pluginEnabled.value)
const lineageRequiresReview = computed(() => Boolean(overview.value?.lineage?.impact?.requires_review))
const effectiveLineageImpact = computed(() => (
  runLineageImpact.value || overview.value?.lineage?.impact || {}
))
const lineageChangedSections = computed(() => {
  const labels = { sources: '来源', ontology: '本体结构', mapping: '字段映射' }
  return (Array.isArray(effectiveLineageImpact.value.changed_sections) ? effectiveLineageImpact.value.changed_sections : [])
    .map(key => ({ key, label: labels[key] || key }))
})
const lineageChanges = computed(() => (
  Array.isArray(effectiveLineageImpact.value.changes) ? effectiveLineageImpact.value.changes : []
))
const lineageReviewMessage = computed(() => {
  if (effectiveLineageImpact.value.requires_review === false) return '当前已绑定最新血缘快照。'
  return '脚本使用的对象、关系、来源或映射已经变化。修改完成后请发布新的脚本/流程版本；历史运行仍使用原快照。'
})
const currentLineageChecksum = computed(() => String(
  effectiveLineageImpact.value.current_checksum || overview.value?.lineage?.checksum || ''
))
const staleLineageAssets = computed(() => assets.value.filter(asset => {
  const bound = String(asset.lineage_checksum || '').trim()
  return bound && currentLineageChecksum.value && bound !== currentLineageChecksum.value
}))
const scripts = computed(() => assets.value.filter(asset => asset.kind === 'script'))
const dags = computed(() => assets.value.filter(asset => asset.kind === 'dag'))
const readyScripts = computed(() => scripts.value.filter(asset => asset.status === 'ready'))
// 标准同步已从流程节点下线：新流程必须先有可复用脚本。
const canStartFlow = computed(() => readyScripts.value.length > 0)
const dataTargets = computed(() => targets.value.filter(target => !['smart_qa', 'smartqa', 'mql'].includes(String(target.target_type || '').toLowerCase())))
const flowOptions = computed(() => dags.value.map(flow => ({
  value: flow.id,
  label: flow.name || flow.id,
})))
const tabs = computed(() => [
  { key: 'flows', label: '流程', count: dags.value.length },
  { key: 'scripts', label: '脚本', count: scripts.value.length },
  { key: 'runs', label: '执行记录', count: tasks.value.length },
  { key: 'versions', label: '版本', count: assets.value.length },
  { key: 'schedule', label: '计划', count: schedules.value.length },
])
const tabHints = {
  flows: '可运行对象：发布后可连接校验、正式运行、查看节点进度和结果。',
  scripts: '可复用步骤：发布后不会自己运行，需要被流程引用或单独试运行。',
  runs: '每一次脚本发布、试运行、流程执行都会留下记录和日志。',
  versions: '所有脚本/流程版本；修改会生成新版本，历史运行仍绑定旧版本。',
  schedule: '让已发布流程按固定间隔自动运行；首次使用需要先创建计划。',
}
const activeTabHint = computed(() => tabHints[activeTab.value] || '')
function tabHint(key) {
  return tabHints[key] || ''
}
function versionGroupKey(asset) {
  return asset?.version_group || `${asset?.kind || 'asset'}:${asset?.name || asset?.id || ''}`
}

function versionLabel(asset) {
  return Number(asset?.version_no || 1)
}

function groupVersions(asset) {
  if (!asset) return []
  const key = versionGroupKey(asset)
  return assets.value
    .filter(item => item.kind === asset.kind && versionGroupKey(item) === key)
    .sort((a, b) => versionLabel(a) - versionLabel(b))
}

function canCompareAsset(asset) {
  return groupVersions(asset).length >= 2
}

const canCompareAssets = computed(() => assets.value.some(asset => groupVersions(asset).length >= 2))
const compareOptions = computed(() => comparePool.value.map(asset => ({
  value: asset.id,
  label: `v${versionLabel(asset)} · ${asset.name || asset.id}${asset.change_note ? ` · ${asset.change_note}` : ''}`,
})))

function shortId(id) {
  return String(id || '').slice(0, 8)
}

function shortSnapshot(value) {
  return value ? String(value).slice(0, 8) : ''
}

function openLineage() {
  lineageOpen.value = true
}

function lineageChangeLabel(change) {
  return { added: '新增', removed: '删除', modified: '修改' }[change] || change
}

function lineageChangeTone(change) {
  return { added: 'green', removed: 'red', modified: 'orange' }[change] || 'default'
}

function lineageRefLabel(ref) {
  const value = String(ref || '')
  const labels = { source: '来源', mapping: '映射', class: '对象', relationship: '关系' }
  const [kind, ...rest] = value.split(':')
  return `${labels[kind] || kind}: ${rest.join(':')}`
}

async function editLineageAsset(asset) {
  lineageOpen.value = false
  if (asset.kind === 'dag') await editDag(asset)
  else await editScript(asset)
}

function originMeta(origin) {
  return {
    ai_generated: { label: 'AI 生成', color: 'purple' },
    uploaded: { label: '上传文件', color: 'blue' },
    manual: { label: '人工编写', color: 'default' },
  }[origin] || { label: '未标记来源', color: 'default' }
}

function assetStatus(status) {
  const text = String(status || '').toLowerCase()
  if (text === 'ready') return { label: '可用', color: 'success' }
  if (text === 'building') return { label: '编译中', color: 'processing' }
  if (text === 'failed') return { label: '失败', color: 'error' }
  if (text === 'cancelled') return { label: '已取消', color: 'default' }
  return { label: status || '未知', color: 'default' }
}

function taskKindLabel(kind) {
  return { build: '脚本发布', dag: '流程执行' }[kind] || kind || '执行'
}

async function load() {
  if (!projectId.value) return
  loading.value = true
  error.value = ''
  try {
    const [overviewPayload, targetsPayload] = await Promise.all([
      scriptExecution.overview(projectId.value).catch(() => null),
      api.application.getTargets(projectId.value).catch(() => null),
    ])
    overview.value = unwrap(overviewPayload) || {}
    overviewReady.value = Boolean(overviewPayload)
    assets.value = Array.isArray(overview.value.assets) ? overview.value.assets : []
    tasks.value = Array.isArray(overview.value.tasks) ? overview.value.tasks : []
    const targetPayload = unwrap(targetsPayload)
    targets.value = Array.isArray(targetPayload?.items) ? targetPayload.items : []
    schedules.value = []
    scheduleError.value = '当前运行实例未部署定时计划能力；发布流程、运行和版本管理不受影响。'
    if (!permissionStore.snapshot) await permissionStore.load().catch(() => {})
    schedulePoll()
  } catch (err) {
    error.value = err?.message || '同步编排加载失败'
    overviewReady.value = false
  } finally {
    loading.value = false
  }
}

function schedulePoll() {
  stopPoll()
  const busy = assets.value.some(asset => asset.status === 'building')
    || tasks.value.some(task => ['queued', 'running'].includes(String(task.status)))
  if (busy) pollTimer = window.setTimeout(load, 5000)
}

function stopPoll() {
  if (pollTimer) {
    window.clearTimeout(pollTimer)
    pollTimer = null
  }
}

function createScript() {
  editingScript.value = null
  scriptOpen.value = true
}

async function testRunScript(asset) {
  if (!canCreate.value) return
  testingScriptId.value = asset.id
  try {
    const created = unwrap(await scriptExecution.testRunScript(projectId.value, asset.id, { inputs: {} }))
    if (!created?.id) throw new Error('试运行任务创建失败')
    currentRunId.value = created.id
    runOpen.value = true
    message.success('脚本试运行已提交，请查看运行详情')
  } catch (error) {
    message.error(error?.message || '脚本试运行失败')
  } finally {
    testingScriptId.value = ''
  }
}

async function editScript(asset) {
  try {
    const full = unwrap(await scriptExecution.asset(projectId.value, asset.id))
    editingScript.value = { ...asset, payload: full?.payload || full }
    scriptOpen.value = true
  } catch (err) {
    message.error(err?.message || '脚本版本加载失败')
  }
}

function createFlow() {
  editingDag.value = null
  initialScriptId.value = ''
  autoLatestScripts.value = false
  dagOpen.value = true
}

function createFlowFromScript(asset) {
  editingDag.value = null
  initialScriptId.value = asset.id
  autoLatestScripts.value = false
  dagOpen.value = true
}

async function editDag(asset) {
  try {
    const full = unwrap(await scriptExecution.asset(projectId.value, asset.id))
    editingDag.value = { ...asset, payload: full?.payload || full }
    initialScriptId.value = ''
    autoLatestScripts.value = false
    dagOpen.value = true
  } catch (err) {
    message.error(err?.message || '流程版本加载失败')
  }
}

async function updateFlowScripts(asset) {
  try {
    const full = unwrap(await scriptExecution.asset(projectId.value, asset.id))
    editingDag.value = { ...asset, payload: full?.payload || full }
    initialScriptId.value = ''
    autoLatestScripts.value = true
    dagOpen.value = true
  } catch (err) {
    message.error(err?.message || '流程版本加载失败')
  }
}

async function deleteFlow(asset) {
  if (!asset?.id || deletingDagId.value) return
  deletingDagId.value = asset.id
  try {
    const result = unwrap(await scriptExecution.deleteDag(projectId.value, asset.id)) || {}
    message.success(`流程已删除，共清理 ${result.deleted_versions ?? 1} 个版本`)
    await load()
    if (!dags.value.length) activeTab.value = 'flows'
  } catch (err) {
    message.error(err?.message || '删除流程失败')
  } finally {
    deletingDagId.value = ''
  }
}

async function deleteScriptAsset(asset) {
  if (!asset?.id || deletingScriptId.value) return
  deletingScriptId.value = asset.id
  try {
    const result = unwrap(await scriptExecution.deleteScript(projectId.value, asset.id)) || {}
    message.success(`脚本已删除，共清理 ${result.deleted_versions ?? 1} 个版本`)
    await load()
  } catch (err) {
    message.error(err?.message || '删除脚本失败')
  } finally {
    deletingScriptId.value = ''
  }
}

function requestRunDag(asset, dryRun) {
  runInputAsset.value = asset
  runInputDryRun.value = Boolean(dryRun)
  runInputText.value = '{}'
  runInputOpen.value = true
}

async function confirmRunDag() {
  let inputs = {}
  try {
    inputs = JSON.parse(String(runInputText.value || '{}'))
    if (!inputs || Array.isArray(inputs) || typeof inputs !== 'object') throw new Error()
  } catch {
    message.error('运行输入必须是 JSON 对象')
    return
  }
  runInputStarting.value = true
  try {
    await runDag(runInputAsset.value, runInputDryRun.value, inputs)
    runInputOpen.value = false
  } finally {
    runInputStarting.value = false
  }
}

async function runDag(asset, dryRun, inputs = {}) {
  if (!canCreate.value) return
  try {
    const created = unwrap(await scriptExecution.run(projectId.value, asset.id, dryRun, inputs)) || {}
    if (!created.id) throw new Error('运行创建失败')
    currentRunId.value = created.id
    runOpen.value = true
    message.success(dryRun ? '连接校验已提交' : '流程已提交运行')
    await load()
  } catch (err) {
    const detail = err?.apiDetail && typeof err.apiDetail === 'object' ? err.apiDetail : null
    if (detail?.impact || /血缘已变化/.test(String(err?.message || ''))) {
      runLineageImpact.value = detail?.impact || null
      lineageOpen.value = true
      message.warning('血缘已变化，已展开差异；请适配后发布新的流程版本')
    } else {
      message.error(err?.message || '流程运行失败')
    }
  }
}

function openRun(runId) {
  currentRunId.value = String(runId || '')
  runOpen.value = true
}

function openAiDevelopment() {
  const prompt = [
    '我想在数据同步里开发一个自定义同步。',
    '请先读取当前项目的同步编排上下文（目标系统、执行器、已有脚本和流程），再引导我完成：',
    '1）选择数据来源与目标；2）明确转换、校验和输出要求；3）生成脚本或流程草案，发布前让我确认。',
  ].join('')
  if (window.parent === window) {
    message.info('请从项目工作台打开数据同步，再使用「用 AI 开发」')
    return
  }
  window.parent.postMessage({
    type: 'datagov:open-ai-sync-development',
    prompt,
    projectId: projectId.value,
  }, '*')
  message.success('已把请求填入主工作台 AI 对话框，请确认后发送')
}

function formatInterval(seconds) {
  const total = Number(seconds || 0)
  if (total >= 86400 && total % 86400 === 0) return `${total / 86400} 天`
  if (total >= 3600 && total % 3600 === 0) return `${total / 3600} 小时`
  if (total >= 60 && total % 60 === 0) return `${total / 60} 分钟`
  return `${total} 秒`
}

function formatScheduleTime(value) {
  if (!value) return '未安排'
  const date = new Date(value)
  return Number.isNaN(date.getTime()) ? String(value) : date.toLocaleString('zh-CN', { hour12: false })
}

function openSchedule() {
  message.info('当前运行实例未部署定时计划能力')
}

async function createSchedule() {
  const minutes = Number(scheduleForm.value.intervalMinutes || 0)
  if (!scheduleForm.value.flowId) {
    message.warning('请选择流程')
    return
  }
  if (!Number.isFinite(minutes) || minutes < 1) {
    message.warning('执行间隔至少 1 分钟')
    return
  }
  scheduleSaving.value = true
  try {
    const created = unwrap(await scriptExecution.scheduleFlow(projectId.value, scheduleForm.value.flowId, {
      name: scheduleForm.value.name,
      interval_seconds: Math.round(minutes * 60),
    }))
    if (created?.id) schedules.value = [created, ...schedules.value.filter(item => item.id !== created.id)]
    scheduleOpen.value = false
    message.success('定时计划已创建')
    await load()
  } catch (error) {
    message.error(error?.message || '创建定时计划失败')
  } finally {
    scheduleSaving.value = false
  }
}

async function toggleSchedule(schedule, enabled) {
  try {
    await scriptExecution.setScheduleEnabled(projectId.value, schedule.id, Boolean(enabled))
    schedule.enabled = Boolean(enabled)
    message.success(enabled ? '计划已启用' : '计划已停用')
  } catch (error) {
    message.error(error?.message || '更新计划状态失败')
  }
}

async function runScheduleNow(schedule) {
  try {
    const created = unwrap(await scriptExecution.runScheduleNow(projectId.value, schedule.id))
    if (created?.id) {
      await load()
      openRun(created.id)
    }
    message.success('已按计划立即运行')
  } catch (error) {
    message.error(error?.message || '立即运行失败')
  }
}

async function onScriptSaved(asset) {
  await load()
  activeTab.value = 'scripts'
  if (!asset?.id) return
  Modal.confirm({
    title: '脚本已发布',
    content: '现在用这个脚本创建一个流程吗？',
    okText: '创建流程',
    cancelText: '稍后',
    onOk: () => createFlowFromScript(asset),
  })
}

async function onDagSaved(asset) {
  await load()
  activeTab.value = 'flows'
  if (!asset?.id) return
  Modal.confirm({
    title: '流程已发布',
    content: '建议先做连接校验：只检查连接和版本，不执行用户 SQL。',
    okText: '校验连接',
    cancelText: '稍后',
    onOk: () => runDag({ id: asset.id }, true),
  })
}

function openCompare(asset = null) {
  const target = asset || assets.value.find(item => groupVersions(item).length >= 2)
  if (!target) {
    message.info('当前没有可对比的版本：同一个脚本或流程至少需要发布两个版本')
    return
  }
  const pool = groupVersions(target)
  if (pool.length < 2) {
    message.info('该脚本/流程只有一个版本，发布新版本后才能对比')
    return
  }
  comparePool.value = pool
  compareAfter.value = pool[pool.length - 1].id
  compareBefore.value = pool[pool.length - 2].id
  compareDiff.value = ''
  compareOpen.value = true
}

async function runCompare() {
  if (!compareBefore.value || !compareAfter.value) return
  compareLoading.value = true
  compareDiff.value = ''
  try {
    const payload = unwrap(await scriptExecution.compare(projectId.value, compareBefore.value, compareAfter.value)) || {}
    compareDiff.value = payload.diff || '两个版本没有差异'
  } catch (err) {
    message.error(err?.message || '版本对比失败')
  } finally {
    compareLoading.value = false
  }
}

onMounted(async () => {
  await load()
  const runId = String(route.query.run_id || route.query.run || '').trim()
  if (runId) {
    activeTab.value = 'runs'
    openRun(runId)
  }
})
onBeforeUnmount(stopPoll)
</script>

<style scoped>
.flows-page {
  display: flex;
  flex-direction: column;
  gap: 14px;
}
.v2-page-head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 16px;
  flex-wrap: wrap;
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
.flows-alert {
  margin: 0;
}
.lineage-summary {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 10px;
  margin-bottom: 12px;
}
.lineage-summary > div {
  display: grid;
  gap: 4px;
  padding: 10px 12px;
  border: 1px solid #e5eaf2;
  border-radius: 10px;
  background: #f8fafc;
}
.lineage-summary span,
.lineage-muted,
.lineage-asset-row span {
  color: #64748b;
  font-size: 12px;
}
.lineage-summary strong {
  color: #1e293b;
  font-size: 13px;
}
.lineage-alert {
  margin-bottom: 12px;
}
.lineage-update-steps {
  display: grid;
  gap: 4px;
  margin-bottom: 12px;
  padding: 10px 12px;
  border: 1px solid #dbeafe;
  border-radius: 10px;
  background: #eff6ff;
  color: #475569;
  font-size: 12px;
}
.lineage-update-steps strong {
  color: #1e3a8a;
  font-size: 13px;
}
.lineage-block {
  display: grid;
  gap: 8px;
  margin-top: 14px;
}
.lineage-block h4 {
  margin: 0;
  color: #334155;
  font-size: 13px;
}
.lineage-change-list,
.lineage-assets {
  display: grid;
  gap: 6px;
}
.lineage-change-row,
.lineage-asset-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  padding: 8px 10px;
  border: 1px solid #edf0f5;
  border-radius: 8px;
}
.lineage-change-row {
  justify-content: flex-start;
}
.lineage-change-row code {
  color: #475569;
  font-size: 12px;
  word-break: break-all;
}
.lineage-asset-row > div {
  display: grid;
  gap: 3px;
}
.flows-explainer-link {
  align-self: flex-start;
  padding-left: 0;
}
.flows-tab-hint {
  margin: -4px 0 8px;
  color: #64748b;
  font-size: 11.5px;
  line-height: 1.6;
}
.flows-context-bar {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px 18px;
  padding: 10px 14px;
  border: 1px solid #e8ecf3;
  border-radius: 12px;
  background: #fff;
}
.flows-context-item {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  color: #64748b;
  font-size: 11.5px;
}
.flows-context-item strong {
  color: #334155;
  font-size: 12px;
}
.flows-context-dot {
  width: 6px;
  height: 6px;
  border-radius: 50%;
  background: #cbd5e1;
}
.flows-context-dot.is-ok {
  background: #22c55e;
}
.flows-context-langs {
  gap: 0;
}
.flows-context-guide {
  padding-right: 0;
}
.flows-ai-button {
  margin-left: auto;
}
.flows-start {
  display: flex;
  flex-direction: column;
  gap: 12px;
  padding: 16px;
  border: 1px solid #e8ecf3;
  border-radius: 14px;
  background: #fff;
}
.flows-ai-entry {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 14px;
  padding: 11px 13px;
  border: 1px solid #c7d2fe;
  border-radius: 10px;
  background: #eef2ff;
}
.flows-ai-entry-copy {
  display: flex;
  flex-direction: column;
  gap: 3px;
  min-width: 0;
}
.flows-ai-entry-badge {
  width: fit-content;
  padding: 1px 7px;
  border-radius: 999px;
  background: #fff;
  color: #4338ca;
  font-size: 10px;
  font-weight: 600;
}
.flows-ai-entry-copy strong {
  color: #1e293b;
  font-size: 12.5px;
}
.flows-ai-entry-copy p {
  margin: 0;
  color: #475569;
  font-size: 11px;
  line-height: 1.65;
}
.flows-start-head {
  display: flex;
  flex-direction: column;
  gap: 3px;
}
.flows-start-head strong {
  color: #111827;
  font-size: 14px;
}
.flows-start-head span {
  color: #64748b;
  font-size: 11.5px;
  line-height: 1.6;
}
.flows-start-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 10px;
}
.flows-start-card {
  display: flex;
  flex-direction: column;
  align-items: flex-start;
  gap: 7px;
  padding: 13px;
  border: 1px solid #c7d2fe;
  border-radius: 11px;
  background: #eef2ff;
}
.flows-start-card.is-secondary {
  border-color: #e2e8f0;
  background: #f8fafc;
}
.flows-start-card-label {
  padding: 1px 7px;
  border-radius: 999px;
  background: #fff;
  color: #4338ca;
  font-size: 10px;
  font-weight: 600;
}
.flows-start-card h3 {
  margin: 0;
  color: #111827;
  font-size: 14px;
}
.flows-start-card p {
  margin: 0;
  color: #475569;
  font-size: 11.5px;
  line-height: 1.65;
}
.flows-start-card ul {
  margin: 0;
  padding-left: 16px;
  color: #64748b;
  font-size: 11px;
  line-height: 1.75;
}
.flows-start-hint {
  color: #b45309;
  font-size: 10.5px;
}
.flows-start-path {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 6px;
  padding: 8px 10px;
  border-radius: 8px;
  background: #f8fafc;
  color: #64748b;
  font-size: 10.5px;
}
.flows-start-path b {
  color: #475569;
  font-weight: 500;
}
.flows-start-path i {
  color: #94a3b8;
  font-style: normal;
}
.flows-list-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  margin-bottom: 8px;
}
.flows-list-head strong {
  color: #334155;
  font-size: 13px;
}
.flows-status {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 12px;
  padding: 14px 18px;
  background: #fff;
  border: 1px solid #e8ecf3;
  border-radius: 14px;
}
.flows-status-item {
  display: flex;
  flex-direction: column;
  gap: 3px;
  min-width: 0;
}
.flows-status-item > span {
  color: #94a3b8;
  font-size: 12px;
}
.flows-status-item > strong {
  color: #111827;
  font-size: 15px;
}
.flows-status-item > em {
  font-style: normal;
  color: #64748b;
  font-size: 12px;
}
.flows-lang-row {
  display: flex;
  flex-wrap: wrap;
  gap: 4px;
}
.flows-muted {
  color: #94a3b8;
  font-size: 12px;
}
.flows-explainer {
  display: grid;
  grid-template-columns: minmax(0, 1.25fr) minmax(0, 1fr);
  gap: 18px;
  margin: 14px 0 16px;
  padding: 16px 18px;
  border: 1px solid #e2e8f0;
  border-radius: 14px;
  background: #fff;
}
.flows-explainer-main {
  display: flex;
  flex-direction: column;
  gap: 4px;
}
.flows-eyebrow {
  color: #6366f1;
  font-size: 10.5px;
  font-weight: 600;
}
.flows-explainer-main h3 {
  margin: 0;
  color: #111827;
  font-size: 15px;
  line-height: 1.45;
}
.flows-explainer-main p {
  margin: 0;
  color: #64748b;
  font-size: 12px;
  line-height: 1.75;
}
.flows-explainer-grid {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 8px;
}
.flows-explainer-grid article {
  display: flex;
  flex-direction: column;
  gap: 2px;
  padding: 9px 10px;
  border-radius: 9px;
  background: #f8fafc;
}
.flows-explainer-grid strong {
  color: #334155;
  font-size: 11.5px;
}
.flows-explainer-grid span {
  color: #94a3b8;
  font-size: 10.5px;
  line-height: 1.55;
}
@media (max-width: 1100px) {
  .flows-explainer {
    grid-template-columns: 1fr;
    padding: 14px;
    gap: 12px;
  }
  .flows-explainer-grid {
    display: none;
  }
  .flows-status {
    grid-template-columns: repeat(2, minmax(0, 1fr));
    gap: 10px;
    padding: 12px 14px;
  }
}
@media (max-width: 620px) {
  .flows-status {
    grid-template-columns: 1fr;
  }
}
.flows-empty {
  display: flex;
  flex-direction: column;
  gap: 16px;
  padding: 24px;
  background: #fff;
  border: 1px solid #e8ecf3;
  border-radius: 16px;
}
.flows-empty-head {
  display: flex;
  flex-direction: column;
  gap: 4px;
}
.flows-empty-head strong {
  color: #111827;
  font-size: 16px;
}
.flows-empty-head span {
  color: #64748b;
  font-size: 13px;
}
.flows-steps {
  display: grid;
  grid-template-columns: repeat(5, minmax(0, 1fr));
  gap: 10px;
}
.flows-steps article {
  display: flex;
  flex-direction: column;
  gap: 4px;
  padding: 14px;
  border-radius: 12px;
  background: #f8fafc;
  border: 1px solid #eef2f7;
}
.flows-steps i {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 22px;
  height: 22px;
  border-radius: 999px;
  background: #eef2ff;
  color: #4338ca;
  font-style: normal;
  font-size: 11px;
  font-weight: 700;
}
.flows-steps strong {
  color: #111827;
  font-size: 13px;
}
.flows-steps span {
  color: #64748b;
  font-size: 12px;
  line-height: 1.6;
}
.flows-tabs {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  padding: 3px;
  border-radius: 10px;
  background: #f1f5f9;
  align-self: flex-start;
}
.flows-tabs button {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  height: 30px;
  padding: 0 14px;
  border: 1px solid transparent;
  border-radius: 8px;
  background: transparent;
  color: #64748b;
  font-size: 13px;
  cursor: pointer;
}
.flows-tabs button span {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  min-width: 18px;
  height: 18px;
  padding: 0 5px;
  border-radius: 999px;
  background: #e2e8f0;
  color: #475569;
  font-size: 11px;
}
.flows-tabs button.active {
  background: #fff;
  border-color: #e0e7ff;
  color: #4338ca;
  font-weight: 600;
  box-shadow: 0 1px 2px rgba(15, 23, 42, 0.08);
}
.flows-tabs button.active span {
  background: #eef2ff;
  color: #4338ca;
}
.flows-list {
  display: flex;
  flex-direction: column;
  gap: 10px;
}
.flows-card {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 16px;
  padding: 14px 16px;
  background: #fff;
  border: 1px solid #e8ecf3;
  border-radius: 12px;
}
.flows-card:hover {
  border-color: #c7d2fe;
}
.flows-card-main {
  display: flex;
  flex-direction: column;
  gap: 5px;
  min-width: 0;
}
.flows-card-title {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}
.flows-card-title strong {
  color: #111827;
  font-size: 13px;
}
.flows-version-note {
  margin: 2px 0 0;
  color: #475569;
  font-size: 11px;
  line-height: 1.6;
}
.flows-card-meta {
  display: flex;
  align-items: center;
  gap: 12px;
  flex-wrap: wrap;
  color: #94a3b8;
  font-size: 12px;
}
.flows-card-error {
  color: #be123c;
}
.flows-card-actions {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
  flex: 0 0 auto;
}
.compare-toolbar {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
}
.compare-hint {
  margin: 8px 0;
  color: #94a3b8;
  font-size: 12px;
}
.compare-diff {
  margin: 0;
  padding: 12px;
  max-height: 52vh;
  overflow: auto;
  border-radius: 10px;
  background: #0f172a;
  color: #d1fae5;
  font-size: 11px;
  line-height: 1.6;
  white-space: pre-wrap;
  overflow-wrap: anywhere;
}
@media (max-width: 980px) {
  .flows-start-grid {
    grid-template-columns: 1fr;
  }
  .flows-ai-entry {
    align-items: flex-start;
    flex-direction: column;
  }
  .flows-steps {
    grid-template-columns: 1fr;
  }
  .flows-card {
    flex-direction: column;
    align-items: flex-start;
  }
}
</style>

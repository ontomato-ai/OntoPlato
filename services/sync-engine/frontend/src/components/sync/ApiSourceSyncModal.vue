<template>
  <a-modal
    :open="open"
    :title="wizardOpen ? (editingId ? '编辑 API 同步策略' : '新建 API 同步策略') : 'API 数据来源同步'"
    :width="wizardOpen ? 'min(820px, calc(100vw - 48px))' : 'min(960px, calc(100vw - 48px))'"
    :footer="null"
    :mask-closable="!saving && !runningId"
    @update:open="value => emit('update:open', value)"
  >
    <div v-if="!wizardOpen" class="api-sync-home">
      <div class="api-sync-version-note">
        <InfoCircleOutlined />
        <span>本体版本：策略可跟随最新已发布版本，或固定到一个已发布版本；每次派发都会冻结所用版本。</span>
      </div>
      <a-tabs v-model:activeKey="activeView" class="api-sync-tabs">
        <a-tab-pane key="policies" tab="同步策略" />
        <a-tab-pane key="dispatches" tab="同步记录" />
      </a-tabs>
      <div v-if="activeView === 'policies'" class="api-sync-home__toolbar">
        <a-button type="primary" :disabled="!bindings.length" @click="startCreate">新建同步策略</a-button>
        <a-button :loading="loading" @click="refresh">刷新</a-button>
        <span class="api-sync-home__hint">已绑定 API 表 {{ bindings.length }} 个 · 策略 {{ policies.length }} 个</span>
      </div>

      <div v-if="activeView === 'policies' && policies.length" class="api-sync-policy-filter">
        <a-input v-model:value="policySearch" allow-clear placeholder="搜索策略名 / 编号 / 来源表 / 技术 ID / 批次" />
        <span class="api-sync-home__hint">最近派发优先；从未派发按创建时间倒序 · {{ visiblePolicies.length }} / {{ policies.length }} 条</span>
      </div>

      <!-- 右栏用堆叠卡片，来源表完整列出，技术 ID 可展开。 -->
      <div v-if="activeView === 'dispatches'" class="api-sync-dispatch-list">
        <a-spin :spinning="dispatchesLoading">
          <div v-for="row in sortedDispatches" :key="row.id" class="api-sync-policy-card">
            <header class="api-sync-policy-head">
              <div class="api-sync-policy-title">
                <strong>{{ row.policy_name || ('策略 #' + row.policy_id) }}</strong>
                <a-tag :color="dispatchTone(row.status)">{{ apiSourceRetryable(row) ? '等待重试' : dispatchText(row.status) }}</a-tag>
              </div>
              <span class="api-sync-muted">{{ formatTime(apiDispatchTime(row)) }}</span>
            </header>
            <div class="api-sync-policy-meta">
              <span>派发 #{{ row.id }}</span>
              <a-tag v-if="row.row_limit" color="purple">限量 · 最多 {{ row.row_limit }} 行</a-tag>
              <span v-if="row.release_batch_id">批次 #{{ row.release_batch_id }}</span>
              <span v-if="row.attempt_count > 1">第 {{ row.attempt_count }} 次尝试</span>
            </div>
            <div v-if="row.error_message" class="api-sync-policy-error">
              <strong>{{ apiSourceError(row.error_message).code ? `[${apiSourceError(row.error_message).code}] ` : '' }}{{ apiSourceError(row.error_message).message }}</strong>
              <details v-if="apiSourceError(row.error_message).details"><summary>展开技术详情</summary><pre>{{ apiSourceError(row.error_message).details }}</pre></details>
            </div>
            <a-button v-if="row.status === 'failed' && row.release_batch_id" size="small" type="primary" :loading="retryingDispatchId === row.id" @click="retryDispatch(row)">重试此派发</a-button>
            <a-button v-else-if="!row.row_limit && apiSourceRetryable(row) && row.policy_id" size="small" type="primary" :loading="runningId === row.policy_id" @click="runNow({ id: row.policy_id })">重新派发</a-button>
            <span v-if="row.status === 'failed' && !row.release_batch_id" class="api-sync-muted">{{ row.row_limit ? '未生成批次；可在策略卡片中重新发起限量同步。' : '该失败记录未生成批次；可重新派发当前策略。' }}</span>
            <span v-if="row.status === 'failed' && row.release_payload?.scope_config?.release_candidate_id" class="api-sync-muted">失败版本：候选 #{{ apiSourceFailedReleaseCandidateId(row) }}</span>
          </div>
          <a-empty v-if="!dispatchesLoading && !dispatches.length" description="还没有 API 数据来源同步记录：到「策略」里点「立即同步一次」." />
        </a-spin>
      </div>

      <div v-if="activeView === 'policies' && policies.length" class="api-sync-policy-list">
        <article v-for="record in visiblePolicies" :key="record.id" class="api-sync-policy-card">
          <header class="api-sync-policy-head">
            <div class="api-sync-policy-title">
              <strong>{{ record.name }}</strong>
              <a-tag :color="record.status === 'enabled' ? 'green' : record.status === 'blocked' ? 'orange' : 'default'">
                {{ statusText(record.status) }}
              </a-tag>
            </div>
            <a-button size="small" type="text" :loading="runningId === record.id" @click="runNow(record)">立即同步一次</a-button>
          </header>
          <div class="api-sync-policy-meta">
            <span>策略 #{{ record.id }}</span>
            <span>计划：{{ displaySchedule(record) }}</span>
            <span>Checkpoint：v{{ record.checkpoint?.committed_version ?? 0 }}</span>
            <span>目标：{{ targetNamesOf(record) || '-' }}</span>
            <span v-if="record.blocked_reason">自动同步：{{ policyBlockedText(record.blocked_reason) }}</span>
          </div>
          <div class="api-sync-policy-sources">
            <span class="api-sync-home__hint">来源表 · {{ sourcesOf(record).length }} 张</span>
            <div v-for="source in sourcesOf(record)" :key="source.id" class="api-sync-policy-source">
              <strong>{{ source.label }}</strong>
              <details><summary>查看技术 ID</summary><span>{{ source.technical }}</span></details>
            </div>
            <span v-if="!sourcesOf(record).length" class="api-sync-home__hint">未提供来源表绑定</span>
          </div>
          <div class="api-sync-policy-dispatch">
            <template v-if="record.latest_dispatch">
              <span>最近派发：</span>
              <a-tooltip :title="record.latest_dispatch.error_message || ''">
                <a-tag :color="dispatchTone(record.latest_dispatch.status)">{{ apiSourceRetryable(record.latest_dispatch) ? '等待重试' : dispatchText(record.latest_dispatch.status) }}</a-tag>
              </a-tooltip>
              <a-tag v-if="record.latest_dispatch.row_limit" color="purple">限量 · 最多 {{ record.latest_dispatch.row_limit }} 行</a-tag>
              <span class="api-sync-muted">{{ formatTime(apiDispatchTime(record.latest_dispatch)) }}</span>
              <span>派发 #{{ record.latest_dispatch.id }}</span>
              <span v-if="!record.latest_dispatch.release_batch_id" class="api-sync-muted">尚未生成批次</span>
              <a v-if="record.latest_dispatch.release_batch_id" class="api-sync-link" @click="activeView = 'dispatches'">
                查看批次 #{{ record.latest_dispatch.release_batch_id }}
              </a>
              <div v-if="record.latest_dispatch.error_message" class="api-sync-policy-error">
                <strong>{{ apiSourceError(record.latest_dispatch.error_message).code ? `[${apiSourceError(record.latest_dispatch.error_message).code}] ` : '' }}{{ apiSourceError(record.latest_dispatch.error_message).message }}</strong>
                <details v-if="apiSourceError(record.latest_dispatch.error_message).details"><summary>展开技术详情</summary><pre>{{ apiSourceError(record.latest_dispatch.error_message).details }}</pre></details>
              </div>
              <a-button v-if="record.latest_dispatch.status === 'failed' && record.latest_dispatch.release_batch_id" size="small" type="primary" :loading="retryingDispatchId === record.latest_dispatch.id" @click="retryDispatch(record.latest_dispatch)">重试此派发</a-button>
              <a-button v-else-if="!record.latest_dispatch.row_limit && apiSourceRetryable(record.latest_dispatch)" size="small" type="primary" :loading="runningId === record.id" @click="runNow(record)">重新派发</a-button>
              <span v-if="record.latest_dispatch.status === 'failed' && !record.latest_dispatch.release_batch_id" class="api-sync-muted">{{ record.latest_dispatch.row_limit ? '未生成批次；可在策略卡片中重新发起限量同步。' : '该失败记录未生成批次；可重新派发当前策略。' }}</span>
              <span v-if="record.latest_dispatch.status === 'failed' && record.latest_dispatch.release_payload?.scope_config?.release_candidate_id" class="api-sync-muted">失败版本：候选 #{{ apiSourceFailedReleaseCandidateId(record.latest_dispatch) }}</span>
            </template>
            <span v-else class="api-sync-muted">最近派发：还未同步过</span>
          </div>
          <footer class="api-sync-policy-actions">
            <a-button size="small" type="link" @click="startEdit(record)">编辑</a-button>
            <a-button size="small" type="link" :loading="togglingId === record.id" @click="toggleEnabled(record)">
              {{ record.status === 'paused' ? '启用' : '暂停' }}
            </a-button>
            <a-popconfirm
              title="删除该策略？会同时清理它的派发/同步历史（已写入目标的数据不受影响）。"
              ok-text="删除"
              cancel-text="取消"
              @confirm="deletePolicy(record)"
            >
              <a-button size="small" type="link" danger :loading="deletingId === record.id">删除</a-button>
            </a-popconfirm>
          </footer>
        </article>
        <a-empty v-if="!visiblePolicies.length" description="没有匹配的策略，请调整搜索条件" />
      </div>

      <a-empty
        v-if="activeView === 'policies' && !loading && !policies.length"
        :description="bindings.length ? '还没有 API 同步策略：按向导选择 API 表、计划和目标系统即可。' : '这个数据来源还没有可用的 API 表绑定，请先在数据来源里完成「测试并发现资源」。'"
      />
    </div>

    <div v-else class="api-sync-wizard">
      <a-steps
        size="small"
        :current="step"
        :items="stepItems"
        class="api-sync-wizard__steps"
      />

      <!-- ① 选择 API 表 -->
      <div v-show="step === 0" class="api-sync-step">
        <div class="api-sync-field">
          <label>要同步的 API 表（可多选）</label>
          <a-input
            v-model:value="bindingSearch"
            allow-clear
            placeholder="搜索数据来源或表名"
            class="api-sync-binding-search"
          />
          <div class="api-sync-binding-list" role="group">
            <div
              v-for="binding in filteredBindings"
              :key="binding.id"
              class="api-sync-binding-row"
              :class="{ selected: form.resource_binding_ids.includes(binding.id) }"
              role="button"
              :tabindex="editingId ? -1 : 0"
              @click="toggleBinding(binding.id, !form.resource_binding_ids.includes(binding.id))"
              @keydown.enter.prevent="toggleBinding(binding.id, !form.resource_binding_ids.includes(binding.id))"
            >
              <a-checkbox
                :checked="form.resource_binding_ids.includes(binding.id)"
                :disabled="Boolean(editingId)"
                @click.stop
                @change="event => toggleBinding(binding.id, event.target.checked)"
              />
              <div class="api-sync-binding-main">
                <strong>{{ displayBindingLabel(binding) }}</strong>
                <details class="api-sync-binding-ids" @click.stop @keydown.stop><summary>查看技术 ID</summary>{{ apiBindingPresentation(binding).technical }}</details>
                <div class="api-sync-binding-checks">
                  <a-tag
                    :color="isCertified(binding) ? 'green' : (certificationInfo(binding).attempted ? 'red' : 'orange')"
                    :title="certificationInfo(binding).attempted && !isCertified(binding) ? `认证完成但未通过：${certificationInfo(binding).missing.join('、')}。这些是源接口能力缺失，不是操作错误。` : ''"
                  >
                    {{ isCertified(binding)
                      ? '增量能力已认证'
                      : (certificationInfo(binding).attempted
                        ? `认证未通过（${certificationInfo(binding).passed}/${certificationInfo(binding).total}）`
                        : '未认证') }}
                  </a-tag>
                  <template v-if="binding.capability_report?.checks">
                    <a-tooltip
                      v-for="(label, key) in checkLabels"
                      :key="key"
                      :title="checkExplanations[key]"
                    >
                      <span
                        class="api-sync-check"
                        :class="binding.capability_report.checks[key] ? 'is-ok' : 'is-missing'"
                      >{{ binding.capability_report.checks[key] ? '✓ ' : '✗ ' }}{{ label }}</span>
                    </a-tooltip>
                  </template>
                  <span v-if="binding.capability_report?.certification_stale_reason" class="api-sync-muted">
                    （结构已变化，需重新认证）
                  </span>
                  <span v-if="certifyErrors[binding.id]" class="api-sync-certify-error">
                    {{ certifyErrors[binding.id] }}
                  </span>
                </div>
              </div>
              <a-button
                size="small"
                type="link"
                :loading="certifyingId === binding.id"
                @click.stop="certifyBinding(binding)"
              >{{ isCertified(binding) ? '重新认证' : '认证' }}</a-button>
            </div>
            <a-empty v-if="!filteredBindings.length" description="没有匹配的 API 表" />
          </div>
          <div class="api-sync-field__hint">
            所选 API 表会保存为一条同步策略，并在一次任务里统一读取、统一写入目标。未认证的表只能手动同步（首次按全量读取）。
          </div>
        </div>
        <div v-if="selectedBindings.length" class="api-sync-certify">
          <div class="api-sync-muted">已选 {{ selectedBindings.length }} 张表</div>
          <a-button
            size="small"
            :loading="certifying"
            :disabled="allSelectedCertified"
            @click="certifySelectedBindings"
          >{{ allSelectedCertified ? '所选已全部认证' : `认证选中的 ${selectedBindings.length} 张表` }}</a-button>
        </div>
      </div>

      <!-- ② 同步计划 -->
      <div v-show="step === 1" class="api-sync-step">
        <div class="api-sync-field">
          <label>本体发布版本</label>
          <a-select v-model:value="form.mapping_release_candidate_id" :options="releaseCandidateOptions" :loading="releaseCandidatesLoading" allow-clear placeholder="跟随最新已发布版本" />
          <div class="api-sync-field__hint">留空时每次派发使用最新已发布版本；选择候选后，策略固定使用该版本。派发会记录实际使用版本。</div>
          <div v-if="!releaseCandidates.length && !releaseCandidatesLoading" class="api-sync-field__hint">没有找到可选择的已发布版本；可继续留空跟随最新版本。</div>
        </div>
        <div class="api-sync-field">
          <label>什么时候同步</label>
          <a-radio-group v-model:value="form.frequency" class="api-sync-frequency">
            <a-radio value="manual">只手动同步（不自动运行）</a-radio>
            <a-radio value="hourly" :disabled="!allSelectedCertified">每小时</a-radio>
            <a-radio value="daily" :disabled="!allSelectedCertified">每天</a-radio>
            <a-radio value="weekly" :disabled="!allSelectedCertified">每周</a-radio>
            <a-radio value="custom" :disabled="!allSelectedCertified">自定义 Cron</a-radio>
          </a-radio-group>
        </div>
        <div v-if="form.frequency === 'daily' || form.frequency === 'weekly'" class="api-sync-schedule-row">
          <a-select v-if="form.frequency === 'weekly'" v-model:value="form.weekday" :options="weekdayOptions" style="width: 110px" />
          <a-select v-model:value="form.hour" :options="hourOptions" style="width: 96px" />
          <span>:</span>
          <a-select v-model:value="form.minute" :options="minuteOptions" style="width: 96px" />
        </div>
        <div v-if="form.frequency === 'custom'" class="api-sync-field">
          <a-input v-model:value="form.customCron" placeholder="例如 0 */2 * * *（每 2 小时）" />
          <div class="api-sync-field__hint">Cron 五段式：分 时 日 月 周。</div>
        </div>
        <a-alert
          v-if="!allSelectedCertified"
          type="info"
          show-icon
          :message="uncertifiedExplanation"
        />
        <div class="api-sync-schedule-summary">
          当前计划：<strong>{{ scheduleSummary }}</strong>
          <span v-if="form.frequency === 'manual'" class="api-sync-muted">（策略保存为暂停，点「立即同步一次」手动执行）</span>
        </div>
      </div>

      <!-- ③ 写入目标 -->
      <div v-show="step === 2" class="api-sync-step">
        <div class="api-sync-field">
          <label>写入到哪些目标系统</label>
          <a-select
            v-model:value="form.target_ids"
            mode="multiple"
            :options="targetOptions"
            placeholder="选择目标系统（可多选）"
          />
        </div>
        <div class="api-sync-field">
          <label>命名空间 ID（写入 M3/ONN 目标时需要）</label>
          <a-input-number v-model:value="form.namespace_id" :min="1" style="width: 220px" />
          <div class="api-sync-field__hint">写 PostgreSQL/MySQL 目标可留空；写 ONN/M3 目标时填写命名空间 ID。</div>
        </div>
        <a-checkbox v-model:checked="form.full_mirror">完整镜像并对账删除（目标端删除源侧已不存在的行）</a-checkbox>
      </div>

      <!-- ④ 确认 -->
      <div v-show="step === 3" class="api-sync-step">
        <div class="api-sync-summary">
          <div><span>API 表</span><strong>{{ selectedBindings.length ? selectedBindings.map(displayBindingLabel).join('、') : '-' }}</strong></div>
          <div><span>本体版本</span><strong>{{ selectedReleaseCandidateLabel }}</strong></div>
          <div><span>计划</span><strong>{{ scheduleSummary }}</strong></div>
          <div><span>目标系统</span><strong>{{ selectedTargetLabels || '-' }}</strong></div>
          <div><span>命名空间</span><strong>{{ form.namespace_id || '不指定' }}</strong></div>
          <div><span>完整镜像</span><strong>{{ form.full_mirror ? '是' : '否' }}</strong></div>
        </div>
        <a-alert
          type="warning"
          show-icon
          :message="allSelectedCertified ? '保存后可直接同步' : '有 API 表未通过增量认证：仍可保存并“立即同步一次”，单次按全量读取；自动/定时增量需要先认证。'"
        />
      </div>

      <div class="api-sync-wizard__actions">
        <a-button @click="closeWizard">取消</a-button>
        <a-button v-if="step > 0" @click="step -= 1">上一步</a-button>
        <span v-if="step === 0" class="api-sync-muted">已选 {{ form.resource_binding_ids.length }} 张表</span>
        <a-button v-if="step < 3" type="primary" :disabled="!canNext" @click="step += 1">下一步</a-button>
        <template v-else>
          <a-button :loading="saving" @click="savePolicy(false)">只保存策略</a-button>
          <a-button type="primary" :loading="saving" :disabled="!canSave" @click="savePolicy(true)">保存并立即同步</a-button>
        </template>
      </div>
    </div>
  </a-modal>
</template>

<script setup>
import { computed, reactive, ref, watch } from 'vue'
import { InfoCircleOutlined } from '@ant-design/icons-vue'
import { message } from 'ant-design-vue'
import api from '@/api'
import { formatAppDateTime as formatTime } from '@/utils/time.js'
import { apiBindingPresentation, apiDispatchTime, apiSourceError, apiSourceFailedReleaseCandidateId, apiSourceRetryable, matchesApiSourcePolicy, policySourceBindings, sortApiSourceDispatches, sortApiSourcePolicies } from '@/utils/apiSourcePresentation.js'

const props = defineProps({
  open: { type: Boolean, default: false },
  projectId: { type: [Number, String], default: null },
  targets: { type: Array, default: () => [] },
  activeTargetId: { type: [Number, String], default: null },
  /** 从独立页面打开时：create 直接进新建向导，edit 按 initialPolicyId 直接进编辑 */
  initialAction: { type: String, default: '' },
  initialPolicyId: { type: [Number, String], default: null },
})
const emit = defineEmits(['update:open', 'open-records'])

const loading = ref(false)
const saving = ref(false)
const runningId = ref(null)
const retryingDispatchId = ref(null)
const togglingId = ref(null)
const deletingId = ref(null)
const certifying = ref(false)
const certifyingId = ref(null)
const bindingSearch = ref('')
const activeView = ref('policies')
const dispatches = ref([])
const dispatchesLoading = ref(false)
const releaseCandidatesLoading = ref(false)
const releaseCandidates = ref([])
const certifyErrors = reactive({})
const policySearch = ref('')
const policies = ref([])
const visiblePolicies = computed(() => sortApiSourcePolicies(policies.value).filter(policy => matchesApiSourcePolicy(policy, bindings.value, policySearch.value)))
const sortedDispatches = computed(() => sortApiSourceDispatches(dispatches.value))
const releaseCandidateOptions = computed(() => [
  { label: '跟随最新已发布版本', value: null },
  ...releaseCandidates.value.map(candidate => ({
    label: `${candidate.model_name || candidate.ontology_name || `本体 #${candidate.ontology_id || candidate.model_id || '-'}`} · ${candidate.version || `候选 #${candidate.id}`}${candidate.status === 'superseded' ? '（曾发布）' : ''}`,
    value: Number(candidate.id),
  })),
])
const selectedReleaseCandidateLabel = computed(() => form.mapping_release_candidate_id == null
  ? '跟随最新已发布版本'
  : releaseCandidateOptions.value.find(option => Number(option.value) === Number(form.mapping_release_candidate_id))?.label || `候选 #${form.mapping_release_candidate_id}`)
const sourcesOf = policy => policySourceBindings(policy, bindings.value)
const bindings = ref([])
const wizardOpen = ref(false)
const editingId = ref(null)
const step = ref(0)

const form = reactive({
  resource_binding_ids: [],
  frequency: 'manual',
  hour: 2,
  minute: 0,
  weekday: 1,
  customCron: '0 * * * *',
  target_ids: [],
  namespace_id: null,
  full_mirror: false,
  mapping_release_candidate_id: null,
})

const stepItems = [{ title: '选择 API 表' }, { title: '同步计划' }, { title: '写入目标' }, { title: '确认' }]
const hourOptions = Array.from({ length: 24 }, (_, i) => ({ label: `${String(i).padStart(2, '0')} 时`, value: i }))
const minuteOptions = [0, 5, 10, 15, 20, 30, 40, 45, 50].map(v => ({ label: `${String(v).padStart(2, '0')} 分`, value: v }))
const weekdayOptions = [
  { label: '周一', value: 1 }, { label: '周二', value: 2 }, { label: '周三', value: 3 }, { label: '周四', value: 4 },
  { label: '周五', value: 5 }, { label: '周六', value: 6 }, { label: '周日', value: 0 },
]

function bindingLabel(binding) {
  return apiBindingPresentation(binding).label
}
function displayBindingLabel(binding) {
  return bindingLabel(binding)
}
const bindingOptions = computed(() => bindings.value.map(item => ({
  label: isCertified(item) ? displayBindingLabel(item) : `${displayBindingLabel(item)}（待认证）`,
  value: item.id,
})))
const selectedBindings = computed(() => bindings.value.filter(item => form.resource_binding_ids.includes(item.id)))
const filteredBindings = computed(() => {
  const keyword = String(bindingSearch.value || '').trim().toLowerCase()
  if (!keyword) return bindings.value
  return bindings.value.filter(item => {
    const display = apiBindingPresentation(item)
    return `${display.label} ${display.technical}`.toLowerCase().includes(keyword)
  })
})
function certificationInfo(binding) {
  const report = binding?.capability_report || {}
  const checks = report.checks && typeof report.checks === 'object' ? report.checks : null
  const entries = checks ? Object.entries(checks) : []
  const passed = entries.filter(([, ok]) => ok === true).length
  const missing = entries
    .filter(([key, ok]) => ok !== true)
    .map(([key]) => checkLabels[key] || key)
  return {
    attempted: Boolean(report.certified_at) || entries.length > 0,
    total: entries.length,
    passed,
    missing,
  }
}
const uncertifiedExplanation = computed(() => {
  const missing = [...new Set(
    selectedBindings.value
      .filter(binding => !isCertified(binding))
      .flatMap(binding => certificationInfo(binding).missing),
  )]
  if (missing.length) {
    return `这些接口缺「${missing.join('、')}」能力，因此不能做定时增量；仍可「立即同步一次」，单次会按全量读取。`
      + '如需自动计划，请在该 API 数据来源的接口配置里指定更新时间字段与稳定排序字段（或改用支持增量的接口）。'
  }
  return '所选 API 表尚未通过增量能力认证：现在只能「只手动同步」，首次执行按全量读取。'
})
const checkLabels = {
  resource_readable: '可读取记录',
  stable_record_identity: '记录身份稳定',
  system_updated_at: '有更新时间',
  stable_composite_sort: '稳定排序',
}
const checkExplanations = {
  resource_readable: '接口能正常读取记录（基础可用性）',
  stable_record_identity: '每条记录有稳定唯一标识，重复同步不会重复写入',
  system_updated_at: '接口能按「更新时间」过滤增量；缺失时只能全量读取（需在接口配置里指定 updated_at 字段）',
  stable_composite_sort: '接口支持稳定排序；缺失时并发分页可能漏数据或重复（需接口提供稳定排序字段）',
}
function toggleBinding(bindingId, checked) {
  if (checked) {
    if (!form.resource_binding_ids.includes(bindingId)) form.resource_binding_ids.push(bindingId)
  } else {
    form.resource_binding_ids = form.resource_binding_ids.filter(id => id !== bindingId)
  }
}
function friendlyApiError(error) {
  const text = String(error?.apiDetail?.detail || error?.message || '')
  const lowered = text.toLowerCase()
  if (lowered.includes('worksheetid') || lowered.includes('430022')) {
    return '远端接口表不存在或已被删除：请回到数据来源「测试并发现资源」后重新绑定该表'
  }
  if (lowered.includes('401') || lowered.includes('403') || lowered.includes('unauthor') || lowered.includes('auth_required')) {
    return '接口认证失败：请检查该 API 数据来源的凭证'
  }
  return text || '认证失败'
}

async function certifyBinding(binding) {
  const projectId = Number(props.projectId || 0)
  certifyingId.value = binding.id
  try {
    await api.application.certifyApiSourceBinding(binding.id, { project_id: projectId })
    delete certifyErrors[binding.id]
    await refresh()
    const updated = bindings.value.find(item => item.id === binding.id)
    if (isCertified(updated)) {
      message.success(`${displayBindingLabel(binding)}：增量能力已认证`)
    } else {
      const info = certificationInfo(updated)
      message.warning(
        `${displayBindingLabel(binding)}：认证完成但未通过（${info.passed}/${info.total}）；缺 ${info.missing.join('、')}，只能手动全量同步`,
        8,
      )
    }
  } catch (error) {
    certifyErrors[binding.id] = friendlyApiError(error)
  } finally {
    certifyingId.value = null
  }
}
function isCertified(binding) {
  return Boolean(binding?.capability_report?.incremental_certified)
}
const allSelectedCertified = computed(() => (
  selectedBindings.value.length > 0 && selectedBindings.value.every(isCertified)
))
function isDataSyncTarget(target) {
  const type = String(target?.target_type || target?.type || '').trim().toLowerCase()
  return !['smart_qa', 'smartqa', 'mql'].includes(type)
}
const targetOptions = computed(() => (props.targets || [])
  .filter(item => item && item.id != null && isDataSyncTarget(item))
  .map(item => ({ label: `${item.name || item.target_key || item.id}${item.target_type ? `（${item.target_type}）` : ''}`, value: Number(item.id) })))
const selectedTargetLabels = computed(() => (props.targets || [])
  .filter(item => form.target_ids.includes(Number(item.id)))
  .map(item => item.name || item.target_key || String(item.id)).join('、'))

const effectiveCron = computed(() => {
  if (form.frequency === 'custom') return String(form.customCron || '').trim() || '0 * * * *'
  if (form.frequency === 'manual' || form.frequency === 'hourly') return '0 * * * *'
  if (form.frequency === 'daily') return `${form.minute} ${form.hour} * * *`
  if (form.frequency === 'weekly') return `${form.minute} ${form.hour} * * ${form.weekday}`
  return '0 * * * *'
})
const scheduleEnabled = computed(() => form.frequency !== 'manual')
const scheduleSummary = computed(() => {
  if (form.frequency === 'manual') return '只手动同步'
  if (form.frequency === 'hourly') return '每小时整点'
  const time = `${String(form.hour).padStart(2, '0')}:${String(form.minute).padStart(2, '0')}`
  if (form.frequency === 'daily') return `每天 ${time}`
  if (form.frequency === 'weekly') return `每${(weekdayOptions.find(o => o.value === form.weekday) || {}).label || ''} ${time}`
  return `自定义：${effectiveCron.value}`
})
const canNext = computed(() => {
  if (step.value === 0) return form.resource_binding_ids.length > 0
  if (step.value === 1) return Boolean(scheduleSummary.value)
  if (step.value === 2) return form.target_ids.length > 0
  return true
})
const canSave = computed(() => form.resource_binding_ids.length > 0 && form.target_ids.length > 0)

watch(() => props.open, async value => {
  if (!value) return
  wizardOpen.value = false
  await Promise.all([refresh(), loadReleaseCandidates()])
  if (props.initialAction === 'create' && bindings.value.length) {
    startCreate()
    return
  }
  if (props.initialAction === 'edit' && props.initialPolicyId != null) {
    const record = policies.value.find(item => String(item.id) === String(props.initialPolicyId))
    if (record) startEdit(record)
  }
})
watch(allSelectedCertified, certified => {
  if (!certified && form.frequency !== 'manual') form.frequency = 'manual'
})
watch(() => form.frequency, value => {
  if (value !== 'custom') form.customCron = effectiveCronWithoutCustom(value)
})
function effectiveCronWithoutCustom(frequency) {
  if (frequency === 'hourly' || frequency === 'manual') return '0 * * * *'
  if (frequency === 'daily') return `${form.minute} ${form.hour} * * *`
  if (frequency === 'weekly') return `${form.minute} ${form.hour} * * ${form.weekday}`
  return form.customCron
}

async function loadReleaseCandidates() {
  const projectId = Number(props.projectId || 0)
  if (!projectId) return
  releaseCandidatesLoading.value = true
  try {
    const modelResponse = await api.ontology.listModels(projectId, {}, { silentError: true })
    const modelData = modelResponse?.data || modelResponse || []
    const models = Array.isArray(modelData) ? modelData : modelData.items || []
    const candidatesById = new Map()
    await Promise.all(models.map(async model => {
      const modelId = model.id ?? model.ontology_id
      if (modelId == null) return
      try {
        const response = await api.ontology.listReleaseCandidates(projectId, modelId)
        const candidates = (response?.data || response || {}).items || []
        for (const candidate of candidates) {
          const status = String(candidate.status || '').toLowerCase()
          const publishedAt = candidate.published?.at || candidate.published_at
          if (!publishedAt || !['published', 'superseded'].includes(status)) continue
          const id = candidate.id ?? candidate.candidate_id
          if (id == null) continue
          candidatesById.set(String(id), {
            ...candidate,
            id,
            model_name: model.name || model.ontology_name || model.title,
            ontology_id: modelId,
          })
        }
      } catch { /* 某个本体的候选列表不可用时保留其他本体结果。 */ }
    }))
    releaseCandidates.value = [...candidatesById.values()]
  } catch {
    releaseCandidates.value = []
  } finally {
    releaseCandidatesLoading.value = false
  }
}

async function loadDispatches() {
  const projectId = Number(props.projectId || 0)
  if (!projectId) return
  dispatchesLoading.value = true
  try {
    const response = await api.application.listApiSourceDispatches(projectId, 50)
    dispatches.value = (response?.data || response || {}).items || []
  } catch (error) {
    dispatches.value = []
    message.error(error?.message || 'API 同步记录加载失败')
  } finally {
    dispatchesLoading.value = false
  }
}

watch(activeView, view => { if (view === 'dispatches') loadDispatches() })

async function refresh() {
  const projectId = Number(props.projectId || 0)
  if (!projectId) return
  loading.value = true
  try {
    const [bindingResponse, policyResponse] = await Promise.all([
      api.application.listApiSourceBindings(projectId),
      api.application.listApiSourcePolicies(projectId),
    ])
    bindings.value = (bindingResponse?.data || bindingResponse || {}).items || []
    policies.value = (policyResponse?.data || policyResponse || {}).items || []
    form.resource_binding_ids = form.resource_binding_ids.filter(id => bindings.value.some(item => item.id === id))
  } catch (error) {
    message.error(error?.message || 'API 同步信息加载失败')
  } finally {
    loading.value = false
  }
}

watch([() => props.open, () => props.projectId], ([open]) => {
  if (open) loadReleaseCandidates()
}, { immediate: true })

function startCreate() {
  editingId.value = null
  step.value = 0
  form.resource_binding_ids = []
  form.frequency = 'manual'
  form.hour = 2
  form.minute = 0
  form.weekday = 1
  form.customCron = '0 * * * *'
  const preferred = Number(props.activeTargetId || 0)
  form.target_ids = targetOptions.value.some(item => item.value === preferred) ? [preferred] : []
  form.namespace_id = null
  form.full_mirror = false
  form.mapping_release_candidate_id = null
  wizardOpen.value = true
  if (!releaseCandidates.value.length) loadReleaseCandidates()
}

function startEdit(record) {
  editingId.value = record.id
  step.value = 0
  form.resource_binding_ids = Array.isArray(record.resource_binding_ids) && record.resource_binding_ids.length
    ? record.resource_binding_ids.map(Number)
    : [record.resource_binding_id]
  const allowedTargets = new Set(targetOptions.value.map(item => item.value))
  form.target_ids = Array.isArray(record.target_ids)
    ? record.target_ids.map(Number).filter(id => allowedTargets.has(id))
    : []
  form.namespace_id = record.namespace_id ?? null
  form.full_mirror = Boolean(record.full_mirror)
  form.mapping_release_candidate_id = record.mapping_release_candidate_id == null ? null : Number(record.mapping_release_candidate_id)
  const cron = String(record.cron_expression || '0 * * * *').trim()
  const parts = cron.split(/\s+/)
  const matched = cronStatus(parts)
  form.frequency = matched
  if (matched === 'daily' || matched === 'weekly') {
    form.minute = Number(parts[0]) || 0
    form.hour = Number(parts[1]) || 0
    if (matched === 'weekly') form.weekday = Number(parts[4]) || 1
  }
  form.customCron = cron
  wizardOpen.value = true
}
function cronStatus(parts) {
  if (parts.length !== 5) return 'custom'
  const [min, hour, dom, mon, dow] = parts
  if (min === '0' && hour === '*' && dom === '*' && mon === '*' && dow === '*') return 'hourly'
  if (/^\d+$/.test(min) && /^\d+$/.test(hour) && dom === '*' && mon === '*' && dow === '*') return 'daily'
  if (/^\d+$/.test(min) && /^\d+$/.test(hour) && dom === '*' && mon === '*' && /^\d$/.test(dow)) return 'weekly'
  return 'custom'
}

function closeWizard() {
  wizardOpen.value = false
}

async function savePolicy(runAfter) {
  const projectId = Number(props.projectId || 0)
  if (!projectId || !canSave.value) return
  saving.value = true
  try {
    const base = {
      project_id: projectId,
      cron_expression: effectiveCron.value,
      timezone: 'Asia/Shanghai',
      target_ids: form.target_ids,
      namespace_id: form.namespace_id || null,
      enabled: scheduleEnabled.value,
      full_mirror: Boolean(form.full_mirror),
      mapping_release_candidate_id: form.mapping_release_candidate_id == null ? null : Number(form.mapping_release_candidate_id),
    }
    if (editingId.value) {
      const existing = policies.value.find(item => item.id === editingId.value)
      await api.application.updateApiSourcePolicy(editingId.value, {
        ...base,
        resource_binding_ids: form.resource_binding_ids,
        name: existing?.name || `${selectedBindings.value.length} 张 API 表同步`,
      })
      message.success('同步策略已更新')
    } else {
      const created = await api.application.createApiSourcePolicy({
        ...base,
        resource_binding_ids: form.resource_binding_ids,
        name: `${selectedBindings.value.length} 张 API 表同步`,
      })
      const policyId = (created?.data || created || {}).id
      message.success(`已保存 1 条同步策略（包含 ${form.resource_binding_ids.length} 张表）`)
      if (runAfter && policyId) await runNow({ id: policyId }, true)
    }
    await refresh()
    wizardOpen.value = false
  } catch (error) {
    message.error(error?.message || '策略保存失败')
  } finally {
    saving.value = false
  }
}

async function retryDispatch(dispatch) {
  const projectId = Number(props.projectId || 0)
  if (!projectId || !dispatch?.id || !dispatch.release_batch_id) return
  retryingDispatchId.value = dispatch.id
  try {
    await api.application.retryApiSourceDispatch(dispatch.id, projectId)
    message.success(`已重试派发 #${dispatch.id}`)
    await refresh()
    if (activeView.value === 'dispatches') await loadDispatches()
  } catch (error) {
    message.error(error?.message || '重试派发失败')
  } finally {
    retryingDispatchId.value = null
  }
}

async function runNow(record, silent = false) {
  const projectId = Number(props.projectId || 0)
  if (!projectId || !record?.id) return
  runningId.value = record.id
  try {
    const response = await api.application.runApiSourcePolicyNow(record.id, projectId)
    const data = response?.data || response || {}
    if (data.release_batch_id) message.success(`已发起同步，批次 #${data.release_batch_id}`)
    else if (data.error_message) message.error(`已发起派发，但执行失败：${data.error_message}`)
    else if (!silent) message.success('已发起同步')
    await refresh()
  } catch (error) {
    message.error(error?.message || '立即同步失败')
  } finally {
    runningId.value = null
  }
}

async function certifySelectedBindings() {
  if (!form.resource_binding_ids.length) return
  const projectId = Number(props.projectId || 0)
  certifying.value = true
  let ok = 0
  let failed = 0
  let firstError = ''
  try {
    for (const bindingId of form.resource_binding_ids) {
      try {
        await api.application.certifyApiSourceBinding(bindingId, { project_id: projectId })
        ok += 1
      } catch (error) {
        failed += 1
        certifyErrors[bindingId] = friendlyApiError(error)
        if (!firstError) firstError = certifyErrors[bindingId]
      }
    }
    await refresh()
    const certifiedCount = selectedBindings.value.filter(isCertified).length
    if (failed) message.warning(`${ok} 张已提交认证，${failed} 张失败：${firstError}`, 8)
    else if (certifiedCount < selectedBindings.value.length) {
      message.warning(`认证完成：${certifiedCount}/${selectedBindings.value.length} 张通过；未通过的缺「有更新时间/稳定排序」，只能手动全量同步`, 8)
    } else message.success(`${ok} 张表的增量能力已认证`)
  } finally {
    certifying.value = false
  }
}

async function deletePolicy(record) {
  const projectId = Number(props.projectId || 0)
  if (!projectId || !record?.id) return
  deletingId.value = record.id
  try {
    try {
      await api.application.deleteApiSourcePolicy(record.id, projectId, false)
    } catch (error) {
      const messageText = String(error?.message || '')
      if (!/force|历史|记录/.test(messageText)) throw error
      await api.application.deleteApiSourcePolicy(record.id, projectId, true)
    }
    message.success('策略已删除')
    await refresh()
  } catch (error) {
    message.error(error?.message || '删除策略失败')
  } finally {
    deletingId.value = null
  }
}

async function toggleEnabled(record) {
  const projectId = Number(props.projectId || 0)
  if (!projectId) return
  togglingId.value = record.id
  try {
    await api.application.updateApiSourcePolicy(record.id, {
      project_id: projectId,
      enabled: record.status === 'paused',
    })
    await refresh()
  } catch (error) {
    message.error(error?.message || '策略状态更新失败')
  } finally {
    togglingId.value = null
  }
}

function statusText(status) {
  return { enabled: '已启用', paused: '已暂停', blocked: '已阻断' }[String(status || '').toLowerCase()] || String(status || '-')
}
function policyBlockedText(reason) {
  return {
    incremental_capability_not_certified: '增量能力未认证；仍可立即同步一次，单次按全量读取',
    blocked_delete_capability: '完整镜像删除未认证；可关闭完整镜像后手动同步',
  }[String(reason || '')] || String(reason || '')
}
function dispatchText(status) {
  return { pending: '待派发', queued: '排队中', running: '同步中', completed: '已完成', failed: '失败', coalesced: '已合并' }[String(status || '').toLowerCase()] || String(status || '-')
}
function dispatchTone(status) {
  const key = String(status || '').toLowerCase()
  if (key === 'completed') return 'green'
  if (key === 'failed') return 'red'
  if (key === 'running' || key === 'queued') return 'blue'
  return 'default'
}
function displaySchedule(record) {
  const cron = String(record.cron_expression || '').trim()
  if (!cron) return '只手动同步'
  const parts = cron.split(/\s+/)
  const kind = cronStatus(parts)
  if (kind === 'hourly') return '每小时整点'
  if (kind === 'daily') return `每天 ${String(parts[1]).padStart(2, '0')}:${String(parts[0]).padStart(2, '0')}`
  if (kind === 'weekly') {
    const label = (weekdayOptions.find(o => o.value === Number(parts[4])) || {}).label || `周${parts[4]}`
    return `每${label} ${String(parts[1]).padStart(2, '0')}:${String(parts[0]).padStart(2, '0')}`
  }
  return `自定义：${cron}`
}
function targetNamesOf(record) {
  const ids = Array.isArray(record?.target_ids) ? record.target_ids.map(Number) : []
  return (props.targets || [])
    .filter(item => ids.includes(Number(item.id)))
    .map(item => item.name || item.target_key || String(item.id))
    .join('、')
}
</script>

<style scoped>
.api-sync-home { display: grid; gap: 10px; min-width: 0; }
.api-sync-policy-list { display: grid; gap: 8px; }
.api-sync-policy-card {
  border: 1px solid #e2e8f0;
  border-radius: 8px;
  padding: 10px 12px;
  display: grid;
  gap: 6px;
  background: #fff;
}
.api-sync-policy-head { display: flex; align-items: center; justify-content: space-between; gap: 8px; }
.api-sync-policy-title { display: flex; align-items: center; gap: 8px; min-width: 0; }
.api-sync-policy-title strong { font-size: 13px; color: #1e293b; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.api-sync-policy-meta { display: flex; flex-wrap: wrap; gap: 4px 14px; color: #64748b; font-size: 12px; }
.api-sync-policy-dispatch { color: #475569; font-size: 12px; display: flex; flex-wrap: wrap; align-items: center; gap: 6px; }
.api-sync-policy-error { flex-basis: 100%; color: #dc2626; font-size: 12px; word-break: break-all; }
.api-sync-policy-actions { display: flex; justify-content: flex-end; gap: 4px; }
.api-sync-policies-table :deep(.ant-table-cell) { overflow: hidden; text-overflow: ellipsis; }
.api-sync-policies-table :deep(.ant-table-cell:last-child) { overflow: visible; }
.api-sync-version-note { display: flex; align-items: center; gap: 6px; color: #475569; font-size: 12px; background: #f1f5f9; border-radius: 6px; padding: 6px 10px; }
.api-sync-view-switch { display: flex; align-items: center; gap: 8px; }
.api-sync-home__toolbar { display: flex; flex-wrap: wrap; align-items: center; gap: 8px; }
.api-sync-policy-filter { display: grid; gap: 6px; }
.api-sync-policy-sources { display: grid; gap: 6px; min-width: 0; font-size: 12px; }
.api-sync-policy-source { display: grid; gap: 3px; padding: 7px 9px; border-radius: 6px; background: #f8fafc; overflow-wrap: anywhere; }
.api-sync-policy-source strong { font-weight: 500; color: #334155; }
.api-sync-policy-source details, .api-sync-binding-ids { color: #64748b; font-size: 11px; overflow-wrap: anywhere; }
.api-sync-policy-source summary, .api-sync-binding-ids summary { cursor: pointer; }
.api-sync-policy-head { flex-wrap: wrap; }
.api-sync-binding-main strong { overflow-wrap: anywhere; }
.api-sync-summary strong { min-width: 0; overflow-wrap: anywhere; }
.api-sync-home__hint { color: #64748b; font-size: 12px; }
.api-sync-muted { color: #64748b; font-size: 12px; margin-left: 6px; }
.api-sync-link { margin-left: 6px; font-size: 12px; }
.api-sync-wizard { display: grid; gap: 14px; }
.api-sync-wizard__steps { margin-bottom: 4px; }
.api-sync-step { display: grid; gap: 14px; min-height: 190px; align-content: start; }
.api-sync-field { display: grid; gap: 6px; }
.api-sync-field > label { color: #334155; font-size: 13px; font-weight: 500; }
.api-sync-field__hint { color: #94a3b8; font-size: 12px; }
.api-sync-certify,
.api-sync-preview { display: flex; align-items: center; gap: 10px; flex-wrap: wrap; }
.api-sync-preview { color: #64748b; font-size: 12px; }
.api-sync-binding-search { margin-bottom: 6px; }
.api-sync-binding-list {
  max-height: 300px;
  overflow: auto;
  border: 1px solid #e2e8f0;
  border-radius: 8px;
  padding: 6px;
  display: grid;
  gap: 4px;
}
.api-sync-binding-row {
  display: flex;
  align-items: flex-start;
  gap: 10px;
  padding: 8px 10px;
  border-radius: 6px;
  background: #fff;
}
.api-sync-binding-row { cursor: pointer; }
.api-sync-binding-row.selected { background: #eef2ff; }
.api-sync-binding-main { flex: 1; min-width: 0; display: grid; gap: 4px; }
.api-sync-binding-main strong { font-size: 13px; color: #1e293b; }
.api-sync-binding-checks { display: flex; flex-wrap: wrap; align-items: center; gap: 6px; font-size: 12px; }
.api-sync-check { color: #16a34a; }
.api-sync-check.is-missing { color: #d97706; }
.api-sync-certify-error { color: #dc2626; font-size: 12px; flex-basis: 100%; }
.api-sync-certify__list { display: grid; gap: 4px; max-height: 132px; overflow: auto; }
.api-sync-certify__row { display: flex; align-items: center; gap: 8px; font-size: 12px; color: #475569; }
.api-sync-frequency { display: grid; gap: 6px; }
.api-sync-schedule-row { display: flex; align-items: center; gap: 8px; }
.api-sync-schedule-summary { color: #475569; font-size: 13px; }
.api-sync-summary { display: grid; gap: 8px; border: 1px solid #e2e8f0; border-radius: 8px; padding: 12px; }
.api-sync-summary > div { display: flex; justify-content: space-between; gap: 12px; font-size: 13px; }
.api-sync-summary span { color: #64748b; }
.api-sync-wizard__actions { display: flex; justify-content: flex-end; gap: 8px; }
</style>

<template>
  <a-modal
    :open="open"
    :title="editingPolicyId ? $t('编辑 API 数据来源同步策略') : $t('API 数据来源同步策略')"
    :ok-text="editingPolicyId ? $t('更新策略') : $t('保存策略')"
    :cancel-text="$t('关闭')"
    width="760px"
    :confirm-loading="saving"
    @update:open="$emit('update:open', $event)"
    @ok="submit"
  >
    <a-alert
      v-if="blockingReason"
      type="warning"
      show-icon
      :message="blockingReasonText"
      class="policy-alert"
    />
    <a-form layout="vertical">
      <div class="policy-grid">
        <a-form-item :label="$t('资源绑定')" required>
          <a-select
            v-model:value="form.resource_binding_id"
            :options="bindingOptions"
            :loading="loading"
            :placeholder="$t('选择已绑定的 API 资源')"
          />
        </a-form-item>
        <div v-if="selectedBinding" class="capability-status">
          <div class="capability-status__head">
            <div>
              <strong>{{ $t('增量能力认证') }}</strong>
              <a-tag :color="incrementalCertified ? 'green' : 'orange'">
                {{ incrementalCertified ? $t('已认证') : $t('待认证') }}
              </a-tag>
            </div>
            <a-button
              size="small"
              :loading="certifyingBindingId === selectedBinding.id"
              @click="certifySelectedBinding"
            >
              {{ incrementalCertified ? $t('重新认证') : $t('认证增量能力') }}
            </a-button>
          </div>
          <div class="capability-status__summary">{{ capabilityStatusSummary }}</div>
          <div v-if="capabilityChecks.length" class="capability-checks">
            <span
              v-for="check in capabilityChecks"
              :key="check.key"
              :class="['capability-check', check.passed ? 'is-passed' : 'is-pending']"
            >
              {{ check.label }} · {{ check.passed ? $t('通过') : $t('未通过') }}
            </span>
          </div>
        </div>
        <a-form-item :label="$t('策略名称')" required>
          <a-input v-model:value="form.name" :placeholder="$t('例如 客户数据每小时增量')" />
        </a-form-item>
        <a-form-item :label="$t('定时计划')" required>
          <FriendlyScheduleEditor v-model="syncScheduleModel" />
        </a-form-item>
        <a-form-item :label="$t('发布目标 ID')">
          <a-input v-model:value="targetIdsText" :placeholder="$t('多个 ID 用逗号分隔')" />
        </a-form-item>
        <a-form-item :label="$t('命名空间 ID')">
          <a-input-number v-model:value="form.namespace_id" :min="1" style="width: 100%" />
        </a-form-item>
      </div>
      <div class="policy-options">
        <a-checkbox
          v-model:checked="form.enabled"
          :disabled="!selectedBinding?.capability_report?.incremental_certified"
        > {{ $t('保存后启用定时增量') }} </a-checkbox>
        <a-checkbox v-model:checked="form.full_mirror">{{ $t('完整镜像并对账删除') }}</a-checkbox>
      </div>
    </a-form>

    <a-table
      v-if="policies.length"
      size="small"
      :pagination="false"
      :columns="policyColumns"
      :data-source="policies"
      :scroll="policyTableScroll"
      row-key="id"
      class="policy-table"
    >
      <template #bodyCell="{ column, record }">
        <template v-if="column.key === 'status'">
          <a-tag :color="record.status === 'enabled' ? 'green' : record.status === 'blocked' ? 'orange' : 'default'">
            {{ statusText(record.status) }}
          </a-tag>
        </template>
        <template v-else-if="column.key === 'checkpoint'">
          v{{ record.checkpoint?.committed_version ?? 0 }}
        </template>
        <template v-else-if="column.key === 'reason'">
          {{ reasonText(record.blocked_reason) }}
        </template>
        <template v-else-if="column.key === 'actions'">
          <a-space :size="4">
            <a-tooltip :title="$t('立即同步一次（未认证时按全量读取）')">
              <a-button
                type="text"
                size="small"
                :loading="runningPolicyId === record.id"
                :aria-label="$t('立即同步一次')"
                @click="runPolicyNow(record)"
              >
                <SyncOutlined />
              </a-button>
            </a-tooltip>
            <a-tooltip :title="$t('编辑策略')">
              <a-button type="text" size="small" :aria-label="$t('编辑策略')" @click="editPolicy(record)">
                <EditOutlined />
              </a-button>
            </a-tooltip>
            <a-tooltip :title="record.status === 'paused' ? $t('启用策略') : $t('暂停策略')">
              <a-button
                type="text"
                size="small"
                :loading="togglingPolicyId === record.id"
                :aria-label="record.status === 'paused' ? $t('启用策略') : $t('暂停策略')"
                @click="togglePolicy(record)"
              >
                <PlayCircleOutlined v-if="record.status === 'paused'" />
                <PauseCircleOutlined v-else />
              </a-button>
            </a-tooltip>
          </a-space>
        </template>
      </template>
    </a-table>
  </a-modal>
</template>

<script setup>
import { computed, reactive, ref, watch } from 'vue'
import { message } from 'ant-design-vue'
import { EditOutlined, PauseCircleOutlined, PlayCircleOutlined, SyncOutlined } from '@ant-design/icons-vue'
import api from '@/api'
import FriendlyScheduleEditor from '@/components/scheduling/FriendlyScheduleEditor.vue'
import { cronToScheduleModel, scheduleModelToCron } from '@/components/scheduling/scheduleCron.js'
import { t } from '@/i18n'

const props = defineProps({
  open: { type: Boolean, default: false },
  projectId: { type: [Number, String], default: null },
  datasource: { type: Object, default: null },
})
const emit = defineEmits(['update:open'])
const loading = ref(false)
const saving = ref(false)
const certifyingBindingId = ref(null)
const editingPolicyId = ref(null)
const togglingPolicyId = ref(null)
const runningPolicyId = ref(null)
const bindings = ref([])
const policies = ref([])
const targetIdsText = ref('')
const form = reactive({
  resource_binding_id: null,
  name: '',
  cron_expression: '0 * * * *',
  timezone: 'Asia/Shanghai',
  namespace_id: null,
  enabled: false,
  full_mirror: false,
})
const syncScheduleModel = computed({
  get: () => cronToScheduleModel(form.cron_expression, form.timezone, 3600),
  set: model => {
    form.cron_expression = scheduleModelToCron(model)
    form.timezone = model.timezone || form.timezone
  },
})
const bindingOptions = computed(() => bindings.value.map(item => ({
  label: t('{0} ({1}) · {2}', [item.resource_name, item.connector_key, item.capability_report?.incremental_certified ? t('已认证') : t('待认证')]),
  value: item.id,
})))
const selectedBinding = computed(() => bindings.value.find(item => item.id === form.resource_binding_id))
const incrementalCertified = computed(() => Boolean(selectedBinding.value?.capability_report?.incremental_certified))
const capabilityChecks = computed(() => Object.entries(selectedBinding.value?.capability_report?.checks || {}).map(([key, passed]) => ({
  key,
  label: capabilityCheckLabel(key),
  passed: passed === true,
})))
const capabilityStatusSummary = computed(() => {
  const report = selectedBinding.value?.capability_report || {}
  if (incrementalCertified.value) {
    return report.certified_at ? t('认证时间：{0}', [report.certified_at]) : t('增量读取前置条件已通过认证')
  }
  if (report.requires_environment_validation) return t('当前环境验证尚未完成；定时增量停用，但仍可立即同步一次并按全量读取')
  return t('未满足固定窗口、更新时间和稳定排序要求；定时增量停用，但仍可立即同步一次并按全量读取')
})
const blockingReason = computed(() => {
  if (form.full_mirror) return 'blocked_delete_capability'
  if (form.enabled && !selectedBinding.value?.capability_report?.incremental_certified) {
    return 'incremental_capability_not_certified'
  }
  return ''
})
const blockingReasonText = computed(() => reasonText(blockingReason.value))
const policyTableScroll = { x: 880 }
const policyColumns = [
  { title: t('策略'), dataIndex: 'name', key: 'name', width: 160 },
  { title: t('状态'), key: 'status', width: 90 },
  { title: t('计划'), dataIndex: 'cron_expression', key: 'cron', width: 120 },
  { title: 'Checkpoint', key: 'checkpoint', width: 110 },
  { title: t('阻断原因'), key: 'reason', width: 240 },
  { title: t('操作'), key: 'actions', width: 132, fixed: 'right' },
]

watch(() => props.open, (value) => {
  if (value) loadState()
})

watch(() => form.resource_binding_id, () => {
  if (!selectedBinding.value?.capability_report?.incremental_certified) form.enabled = false
})

async function loadState() {
  loading.value = true
  try {
    const datasourceId = props.datasource?.id || props.datasource?.datasourceId
    const [bindingResponse, policyResponse] = await Promise.all([
      api.dataAccess.listApiSourceBindings({
        project_id: Number(props.projectId),
        ...(datasourceId ? { datasource_id: datasourceId } : {}),
      }),
      api.dataAccess.listApiSourcePolicies({ project_id: Number(props.projectId) }),
    ])
    bindings.value = (bindingResponse?.data || bindingResponse || {}).items || []
    policies.value = (policyResponse?.data || policyResponse || {}).items || []
    const currentBindingStillAvailable = bindings.value.some(item => item.id === form.resource_binding_id)
    form.resource_binding_id = currentBindingStillAvailable
      ? form.resource_binding_id
      : bindings.value[0]?.id || null
    if (!bindings.value.find(item => item.id === form.resource_binding_id)?.capability_report?.incremental_certified) {
      form.enabled = false
    }
  } catch (error) {
    message.error(error?.message || t('同步策略加载失败'))
  } finally {
    loading.value = false
  }
}

async function submit() {
  if (!form.resource_binding_id || !String(form.name || '').trim()) {
    message.warning(t('请选择资源绑定并填写策略名称'))
    return
  }
  if (form.enabled && !selectedBinding.value?.capability_report?.incremental_certified) {
    message.warning(t('请先完成增量能力认证，再启用定时增量同步'))
    return
  }
  const target_ids = String(targetIdsText.value || '')
    .split(',')
    .map(value => Number(value.trim()))
    .filter(value => Number.isInteger(value) && value > 0)
  if (!target_ids.length) {
    message.warning(t('请选择至少一个发布目标'))
    return
  }
  saving.value = true
  try {
    const payload = {
      project_id: Number(props.projectId),
      ...form,
      name: String(form.name).trim(),
      target_ids,
    }
    if (editingPolicyId.value) {
      await api.dataAccess.updateApiSourcePolicy(editingPolicyId.value, payload)
    } else {
      await api.dataAccess.createApiSourcePolicy(payload)
    }
    message.success(blockingReason.value ? t('策略已保存，当前能力条件未满足') : t('同步策略已保存'))
    editingPolicyId.value = null
    resetForm()
    await loadState()
  } catch (error) {
    message.error(error?.message || t('同步策略保存失败'))
  } finally {
    saving.value = false
  }
}

async function certifySelectedBinding() {
  const binding = selectedBinding.value
  if (!binding?.id || certifyingBindingId.value) return
  certifyingBindingId.value = binding.id
  try {
    const response = await api.dataAccess.certifyApiSourceBinding(binding.id, {
      project_id: Number(props.projectId),
    })
    const certifiedBinding = response?.data || response || {}
    const index = bindings.value.findIndex(item => item.id === binding.id)
    if (index >= 0) bindings.value[index] = certifiedBinding
    const certified = Boolean(certifiedBinding.capability_report?.incremental_certified)
    if (certified) {
      message.success(t('增量能力认证已通过，可以启用定时增量同步'))
      await loadState()
    } else {
      form.enabled = false
      message.warning(t('能力探测已完成，当前环境尚未满足定时增量认证条件'))
    }
  } catch (error) {
    message.error(error?.response?.data?.detail || error?.message || t('增量能力认证失败'))
  } finally {
    certifyingBindingId.value = null
  }
}

function editPolicy(policy) {
  editingPolicyId.value = policy.id
  form.resource_binding_id = policy.resource_binding_id
  form.name = policy.name || ''
  form.cron_expression = policy.cron_expression || '0 * * * *'
  form.timezone = policy.timezone || 'Asia/Shanghai'
  form.namespace_id = policy.namespace_id ?? null
  form.enabled = policy.status === 'enabled'
  form.full_mirror = Boolean(policy.full_mirror)
  targetIdsText.value = (policy.target_ids || []).join(',')
}

async function runPolicyNow(policy) {
  if (!policy?.id || runningPolicyId.value) return
  runningPolicyId.value = policy.id
  try {
    const response = await api.dataAccess.runApiSourcePolicyNow(policy.id, Number(props.projectId))
    const data = response?.data || response || {}
    if (data.error_message) {
      message.error(t('已发起全量同步，但执行失败：{0}', [data.error_message]))
    } else if (data.release_batch_id) {
      message.success(t('已发起同步，批次 #{0}', [data.release_batch_id]))
    } else {
      message.success(t('已发起同步'))
    }
    await loadState()
  } catch (error) {
    message.error(error?.response?.data?.detail || error?.message || t('立即同步失败'))
  } finally {
    runningPolicyId.value = null
  }
}

async function togglePolicy(policy) {
  if (!policy?.id || togglingPolicyId.value) return
  togglingPolicyId.value = policy.id
  try {
    const enabled = policy.status === 'paused'
    await api.dataAccess.updateApiSourcePolicy(policy.id, {
      project_id: Number(props.projectId),
      enabled,
    })
    message.success(enabled ? t('同步策略已启用') : t('同步策略已暂停'))
    await loadState()
  } catch (error) {
    message.error(error?.response?.data?.detail || error?.message || t('同步策略状态更新失败'))
  } finally {
    togglingPolicyId.value = null
  }
}

function resetForm() {
  form.name = ''
  form.cron_expression = '0 * * * *'
  form.timezone = 'Asia/Shanghai'
  form.namespace_id = null
  form.enabled = false
  form.full_mirror = false
  targetIdsText.value = ''
}

function capabilityCheckLabel(key) {
  return {
    resource_readable: t('资源可读'),
    stable_record_identity: t('记录身份稳定'),
    system_updated_at: t('更新时间可用'),
    fixed_window_filter: t('固定窗口过滤'),
    stable_composite_sort: t('复合排序稳定'),
    concurrent_pagination_stable: t('并发分页稳定'),
  }[key] || key
}

function statusText(status) {
  return { enabled: t('已启用'), blocked: t('已阻断'), paused: t('已暂停') }[status] || status
}

function reasonText(reason) {
  return {
    incremental_capability_not_certified: t('增量未认证；仍可立即同步一次，单次按全量读取'),
    blocked_delete_capability: t('完整镜像删除未认证；可关闭完整镜像后手动同步'),
  }[reason] || reason || '-'
}
</script>

<style scoped>
.policy-alert { margin-bottom: 16px; }
.policy-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 0 16px;
}
.capability-status {
  grid-column: 1 / -1;
  margin: -2px 0 16px;
  padding: 12px 0;
  border-top: 1px solid #e2e8f0;
  border-bottom: 1px solid #e2e8f0;
}
.capability-status__head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
}
.capability-status__head > div {
  display: flex;
  align-items: center;
  gap: 8px;
}
.capability-status__summary {
  margin-top: 7px;
  color: #64748b;
  font-size: 12px;
  line-height: 18px;
}
.capability-checks {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  margin-top: 9px;
}
.capability-check {
  padding: 3px 7px;
  border: 1px solid #fed7aa;
  border-radius: 4px;
  background: #fff7ed;
  color: #9a3412;
  font-size: 11px;
  line-height: 16px;
}
.capability-check.is-passed {
  border-color: #bbf7d0;
  background: #f0fdf4;
  color: #166534;
}
.policy-options {
  display: flex;
  gap: 24px;
  margin-bottom: 16px;
}
.policy-table { margin-top: 12px; }
@media (max-width: 720px) {
  .policy-grid { grid-template-columns: minmax(0, 1fr); }
  .policy-options { align-items: flex-start; flex-direction: column; gap: 8px; }
}
</style>

<script setup>
// 系统设置 → 参数配置 → 数据同步默认目标系统（第三个 TAB）
//
// 只在**系统层面**配：支持问数系统 / M3 / PostgreSQL / MySQL / 达梦 DM 五类，各自字段都可以不填。
// 「填了什么」→ 项目在数据同步的「添加目标系统」弹框里就默认带出什么（密码不下发浏览器）；
// 字段填完整且启用的类型，项目打开数据同步时会自动补齐该目标；全都没填=没有这个能力。
// 项目自己怎么建目标由那个弹框决定，这里没有项目级配置。
import { computed, onMounted, reactive, ref } from 'vue'
import { message } from 'ant-design-vue'
import api from '@/api'
import { t } from '@/i18n'

const loading = ref(false)
const saving = ref(false)
const ensuring = ref(false)
const status = ref(null)
const systems = ref([])
const forms = reactive({})
const projectId = ref(undefined)
const projects = ref([])
// 2026-10-16：绑定按「本地用户 × 每套问数系统（endpoint）」各一行，多套问数系统=多行。
const bindings = computed(() => status.value?.bindings || [])

const smartqaForm = computed(() => forms.smart_qa || {})
const supportsDomain = computed(() => true)

function ensureForm(targetType) {
  if (!forms[targetType]) {
    forms[targetType] = { enabled: false, values: {}, passwordFields: {} }
  }
  return forms[targetType]
}

async function load() {
  loading.value = true
  try {
    const view = await api.smartqaIntegration.getDefaultTargets()
    status.value = { ...(status.value || {}), ...view }
    systems.value = Object.values(view?.systems || {})
    for (const system of systems.value) {
      const form = ensureForm(system.target_type)
      form.enabled = false
      form.values = { ...(system.values || {}) }
      form.passwordFields = {}
      for (const field of system.fields || []) {
        if (field.kind === 'bool') {
          form.values[field.key] = String(form.values[field.key] ?? field.default ?? 'false').toLowerCase() === 'true'
        } else if (form.values[field.key] === undefined) {
          form.values[field.key] = field.default ?? ''
        }
      }
    }
    // enabled 从 enabled_types 推
    const enabledTypes = new Set(view?.enabled_types || [])
    for (const [targetType, form] of Object.entries(forms)) {
      form.enabled = enabledTypes.has(targetType)
    }
    await loadMyDomain()
    await loadProjects()
  } catch (error) {
    message.error(error?.message || t('读取默认目标系统失败'))
  } finally {
    loading.value = false
  }
}

async function loadMyDomain() {
  try {
    const mine = await api.smartqaIntegration.getMyDomain()
    status.value = { ...(status.value || {}), ...mine }
  } catch {
    // 无权限时忽略
  }
}

async function loadProjects() {
  try {
    const res = await api.projects.list({ page_size: 200 })
    const data = res?.data ?? res
    projects.value = Array.isArray(data) ? data : (data?.items || [])
  } catch {
    projects.value = []
  }
}

function collectSystems() {
  const payload = {}
  for (const system of systems.value) {
    const form = ensureForm(system.target_type)
    const values = { enabled: form.enabled }
    for (const field of system.fields || []) {
      if (field.kind === 'secret') {
        const typed = form.passwordFields[field.key]
        if (typed) values[field.key] = typed
        continue
      }
      values[field.key] = form.values[field.key]
    }
    payload[system.target_type] = values
  }
  return payload
}

async function save() {
  saving.value = true
  try {
    const view = await api.smartqaIntegration.updateDefaultTargets(collectSystems())
    systems.value = Object.values(view?.systems || systems.value)
    for (const form of Object.values(forms)) form.passwordFields = {}
    message.success(t('默认目标系统已保存'))
    await load()
  } catch (error) {
    message.error(error?.message || t('保存失败'))
  } finally {
    saving.value = false
  }
}

async function ensureDomain() {
  ensuring.value = true
  try {
    const result = await api.smartqaIntegration.ensureMyDomain()
    message.success(result?.reused ? t('已复用同名业务域') : t('已创建业务域并绑定'))
    await loadMyDomain()
  } catch (error) {
    message.error(error?.message || t('创建业务域失败'))
  } finally {
    ensuring.value = false
  }
}

async function ensureProjectTargets() {
  if (!projectId.value) {
    message.warning(t('请先选择项目'))
    return
  }
  ensuring.value = true
  try {
    const result = await api.smartqaIntegration.ensureProjectTarget(projectId.value)
    message.success(result?.message || t('已按默认目标补齐'))
    await load()
  } catch (error) {
    message.error(error?.message || t('补齐失败'))
  } finally {
    ensuring.value = false
  }
}

onMounted(load)
</script>

<template>
  <div class="default-target-panel">
    <div class="panel-head">
      <div>
        <h4>{{ $t('数据同步默认目标系统配置') }}</h4>
        <p> {{ $t('在这里定义各类目标系统的默认连接信息（问数系统 / M3 / PostgreSQL / MySQL，') }}<b>{{ $t('都可以不填') }}</b>{{ $t('）。 填了之后，项目在数据同步的「添加目标系统」弹框里会默认带出这些值；字段填完整并启用的类型， 项目打开数据同步时会自动补齐该目标，用户不必再填地址与账号密码。全都不填=没有默认目标。') }} </p>
      </div>
      <a-tag :color="status?.any_enabled ? 'green' : 'default'">
        {{ status?.any_enabled ? $t('已配置默认目标') : $t('未配置（默认）') }}
      </a-tag>
    </div>

    <a-spin :spinning="loading">
      <a-collapse
        v-if="systems.length"
        :bordered="false"
        :active-key="systems.map(item => item.target_type)"
      >
        <a-collapse-panel
          v-for="system in systems"
          :key="system.target_type"
          :header="system.label"
        >
          <template #extra>
            <a-tag :color="ensureForm(system.target_type).enabled ? 'green' : 'default'">
              {{ ensureForm(system.target_type).enabled ? $t('启用') : $t('未启用') }}
            </a-tag>
          </template>
          <div class="system-body">
            <a-form layout="vertical">
              <a-form-item :label="$t('启用该默认目标')">
                <a-switch v-model:checked="ensureForm(system.target_type).enabled" />
                <span class="hint">{{ $t('启用且必填字段齐全时，项目打开数据同步会自动补齐该目标。') }}</span>
              </a-form-item>
              <div class="field-grid">
                <a-form-item
                  v-for="field in system.fields"
                  :key="field.key"
                  :label="field.label"
                >
                  <a-switch
                    v-if="field.kind === 'bool'"
                    v-model:checked="ensureForm(system.target_type).values[field.key]"
                  />
                  <a-select
                    v-else-if="field.kind === 'select'"
                    v-model:value="ensureForm(system.target_type).values[field.key]"
                    :options="(field.options || []).map(item => ({ label: item, value: item }))"
                  />
                  <a-input-password
                    v-else-if="field.kind === 'secret'"
                    v-model:value="ensureForm(system.target_type).passwordFields[field.key]"
                    :placeholder="system.password_set?.[field.key] ? $t('已配置，留空表示保持原值') : $t('未配置')"
                  />
                  <a-input
                    v-else
                    v-model:value="ensureForm(system.target_type).values[field.key]"
                    :placeholder="field.placeholder"
                  />
                </a-form-item>
              </div>
            </a-form>
          </div>
        </a-collapse-panel>
      </a-collapse>

      <a-divider style="margin: 12px 0;" />

      <div class="domain-block">
        <div class="domain-head">
          <div>
            <h4>{{ $t('我的问数业务域') }}</h4>
            <p>{{ $t('一个本地用户 × 每套问数系统一个业务域（按问数地址区分）；域内多个项目靠命名空间区分。') }}</p>
          </div>
          <a-button
            type="primary"
            :disabled="!smartqaForm.enabled"
            :loading="ensuring"
            @click="ensureDomain"
          > {{ $t('创建/复用我的业务域') }} </a-button>
        </div>
        <div
          v-if="bindings.length"
          class="binding-card"
        >
          <div
            v-for="item in bindings"
            :key="item.id || item.endpoint"
            class="binding-row"
            style="display: block; margin-bottom: 8px;"
          >
            <div class="binding-row">
              <span class="label">{{ $t('问数地址') }}</span>
              <span class="value">{{ item.endpoint || '—' }}</span>
            </div>
            <div class="binding-row">
              <span class="label">{{ $t('业务域') }}</span>
              <span class="value">{{ item.domain_name }}</span>
            </div>
            <div class="binding-row">
              <span class="label">{{ $t('域 ID') }}</span>
              <span class="value">{{ item.domain_id }}</span>
            </div>
            <div class="binding-row">
              <span class="label">{{ $t('域管理员账号') }}</span>
              <span class="value">{{ item.admin_login_code }}</span>
            </div>
          </div>
          <p class="hint"> {{ $t('域管理员首次登录问数系统请立即修改初始密码。') }} </p>
        </div>
        <div
          v-else
          class="domain-empty"
        > {{ $t('当前账号还没有绑定业务域（启用问数默认目标后可创建）。') }} </div>
      </div>

      <a-divider style="margin: 12px 0;" />

      <div class="apply-block">
        <div>
          <h4>{{ $t('把默认目标应用到某个项目') }}</h4>
          <p>{{ $t('按上面的默认配置给项目补齐目标；项目里已有该类型目标时只复用、不覆盖。') }}</p>
        </div>
        <a-select
          v-model:value="projectId"
          style="min-width: 260px;"
          show-search
          option-filter-prop="label"
          :placeholder="$t('选择项目')"
          :options="projects.map(item => ({ label: item.name, value: item.id }))"
        />
        <a-button
          :loading="ensuring"
          :disabled="!projectId || !status?.any_enabled"
          @click="ensureProjectTargets"
        > {{ $t('补齐默认目标') }} </a-button>
      </div>

      <div class="actions">
        <a-button
          type="primary"
          :loading="saving"
          @click="save"
        > {{ $t('保存') }} </a-button>
      </div>
    </a-spin>
  </div>
</template>

<style scoped>
.default-target-panel {
  display: grid;
  gap: 12px;
}
.panel-head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 16px;
}
.panel-head h4,
.domain-head h4,
.apply-block h4 {
  margin: 0 0 6px;
  font-size: 14px;
}
.panel-head p,
.domain-head p,
.apply-block p {
  margin: 0;
  color: #64748b;
  font-size: 12px;
  line-height: 18px;
  max-width: 760px;
}
.system-body {
  max-width: 860px;
}
.field-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(260px, 1fr));
  gap: 0 16px;
}
.domain-head,
.apply-block {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 16px;
  flex-wrap: wrap;
}
.binding-card {
  display: grid;
  gap: 6px;
  margin-top: 10px;
  padding: 12px 14px;
  border: 1px solid #e2e8f0;
  border-radius: 10px;
  background: #f8fafc;
  max-width: 640px;
}
.binding-row {
  display: flex;
  gap: 8px;
  font-size: 12px;
}
.binding-row .label {
  min-width: 84px;
  color: #64748b;
}
.binding-row .value {
  color: #0f172a;
  word-break: break-all;
}
.domain-empty {
  margin-top: 8px;
  color: #94a3b8;
  font-size: 12px;
}
.hint {
  color: #94a3b8;
  font-size: 12px;
  margin-left: 8px;
}
.actions {
  display: flex;
  justify-content: flex-end;
}
</style>

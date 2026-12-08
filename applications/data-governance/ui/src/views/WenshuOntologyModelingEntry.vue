<script setup>
import { computed, h, onMounted, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { message, Modal } from 'ant-design-vue'
import {
  CheckCircleOutlined,
  HistoryOutlined,
  LinkOutlined,
  PlusOutlined,
  ReloadOutlined,
  StopOutlined,
} from '@ant-design/icons-vue'
import api from '@/api'
import { formatAppDateTime } from '@/utils/time.js'
import ProjectCreateModal from '@/components/projects/ProjectCreateModal.vue'
import {
  buildOntologyWorkbenchRoute,
  normalizeEntryContextId,
  resolveBindingProjectSelection,
} from '@/utils/ssoOntologyModeling.js'
import { t } from '@/i18n'

const route = useRoute()
const router = useRouter()
const loading = ref(true)
const submitting = ref(false)
const error = ref('')
const context = ref(null)
const projects = ref([])
const selectedProjectId = ref(undefined)
const reason = ref('')
const createProjectOpen = ref(false)
const historyOpen = ref(false)
const historyLoading = ref(false)
const historyItems = ref([])
const entryContextId = computed(() => normalizeEntryContextId(route.query.entry_context))
const canManageSystemBinding = computed(() => (
  context.value?.can_change_status === true
))

async function loadEligibleProjects() {
  if (!entryContextId.value) return
  const result = await api.sso.listEligibleProjects(entryContextId.value)
  projects.value = Array.isArray(result?.items) ? result.items : []
}

async function loadContext() {
  loading.value = true
  error.value = ''
  selectedProjectId.value = undefined
  try {
    if (!entryContextId.value) throw new Error(t('入口上下文无效，请从问数系统重新进入'))
    context.value = await api.sso.getEntryContext(entryContextId.value)
    const target = buildOntologyWorkbenchRoute(context.value, entryContextId.value)
    if (target) {
      await router.replace(target)
      return
    }
    if ((context.value?.status === 'unbound' && context.value?.can_bind) || (context.value?.status === 'disabled' && canManageSystemBinding.value)) {
      await loadEligibleProjects()
      selectedProjectId.value = resolveBindingProjectSelection(context.value)
    }
  } catch (err) {
    error.value = err?.message || t('读取入口上下文失败')
  } finally {
    loading.value = false
  }
}

async function loadBindingHistory() {
  historyOpen.value = true
  historyLoading.value = true
  try {
    const result = await api.sso.getBindingHistory(entryContextId.value)
    historyItems.value = Array.isArray(result?.items) ? result.items : []
  } finally {
    historyLoading.value = false
  }
}

async function bindNamespace() {
  if (!selectedProjectId.value) {
    message.warning(t('请选择目标项目'))
    return
  }
  submitting.value = true
  try {
    const next = await api.sso.bindNamespace(entryContextId.value, {
      project_id: selectedProjectId.value,
      metadata: {},
    })
    context.value = next
    message.success(t('命名空间绑定成功'))
    await router.replace(buildOntologyWorkbenchRoute(next, entryContextId.value))
  } catch (err) {
    if (err?.response?.status === 409) await loadContext()
  } finally {
    submitting.value = false
  }
}

async function rebindNamespace() {
  if (!selectedProjectId.value || !reason.value.trim()) {
    message.warning(t('请选择目标项目并填写改绑原因'))
    return
  }
  Modal.confirm({
    title: t('确认改绑命名空间？'),
    content: t('改绑会改变问数用户后续进入的数治项目。'),
    okText: t('确认改绑'),
    cancelText: t('取消'),
    async onOk() {
      submitting.value = true
      try {
        context.value = await api.sso.rebindNamespace(entryContextId.value, {
          project_id: selectedProjectId.value,
          version: context.value.binding_version,
          reason: reason.value.trim(),
          confirmed: true,
        })
        message.success(t('命名空间已改绑'))
        await loadContext()
      } catch (err) {
        if (err?.response?.status === 409) await loadContext()
        throw err
      } finally {
        submitting.value = false
      }
    },
  })
}

async function enableBinding() {
  if (!reason.value.trim()) {
    message.warning(t('请填写启用原因'))
    return
  }
  submitting.value = true
  try {
    context.value = await api.sso.changeBindingStatus(entryContextId.value, {
      status: 'active',
      version: context.value.binding_version,
      reason: reason.value.trim(),
    })
    message.success(t('绑定已启用'))
    await loadContext()
  } catch (err) {
    if (err?.response?.status === 409) await loadContext()
  } finally {
    submitting.value = false
  }
}

async function handleProjectCreated(project) {
  await loadEligibleProjects()
  selectedProjectId.value = project?.id
}

onMounted(loadContext)
</script>

<template>
  <main class="entry-page">
    <header class="entry-header">
      <div class="brand-mark"><LinkOutlined /></div>
      <div>
        <h1>{{ $t('问数本体建模入口') }}</h1>
        <p>{{ $t('命名空间与数治项目绑定') }}</p>
      </div>
      <a-button :icon="h(ReloadOutlined)" :loading="loading" @click="loadContext">{{ $t('刷新') }}</a-button>
    </header>

    <section v-if="loading" class="entry-state">
      <a-spin size="large" />
      <span>{{ $t('正在读取安全入口上下文') }}</span>
    </section>

    <section v-else-if="error" class="entry-state error-state">
      <StopOutlined />
      <h2>{{ $t('入口不可用') }}</h2>
      <p>{{ error }}</p>
    </section>

    <template v-else>
      <section class="namespace-band">
        <div>
          <span>{{ $t('问数命名空间') }}</span>
          <strong>{{ context.namespace }}</strong>
        </div>
        <div v-if="context.class_name">
          <span>{{ $t('目标对象') }}</span>
          <strong>{{ context.class_name }}</strong>
        </div>
        <div class="namespace-actions">
          <a-button v-if="context.can_view_history" :icon="h(HistoryOutlined)" @click="loadBindingHistory">{{ $t('操作记录') }}</a-button>
          <a-tag :color="context.status === 'unbound' ? 'gold' : context.status === 'disabled' ? 'default' : 'red'">
            {{ context.status === 'unbound' ? $t('待绑定') : context.status === 'disabled' ? $t('已停用') : $t('无权访问') }}
          </a-tag>
        </div>
      </section>

      <section v-if="context.status === 'forbidden'" class="entry-state">
        <StopOutlined />
        <h2>{{ $t('无权访问已绑定项目') }}</h2>
        <p>{{ $t('该命名空间已绑定到“\u007b0\u007d”，当前账号不是该项目成员。系统不会自动添加成员，请联系项目管理员处理。', [context.project_name]) }}</p>
      </section>

      <section v-else-if="context.status === 'unbound' && !context.can_bind" class="entry-state">
        <StopOutlined />
        <h2>{{ $t('命名空间尚未关联数治项目') }}</h2>
        <p>{{ $t('当前账号没有可执行绑定的项目权限，请联系系统管理员或项目管理员处理。') }}</p>
      </section>

      <section v-else-if="context.status === 'disabled' && !canManageSystemBinding" class="entry-state">
        <StopOutlined />
        <h2>{{ $t('命名空间绑定已停用') }}</h2>
        <p>{{ $t('请联系系统集成管理员恢复绑定后再从问数系统进入。') }}</p>
      </section>

      <section v-else class="binding-form">
        <div class="section-title">
          <div>
            <h2>{{ context.status === 'unbound' ? $t('选择数治项目') : $t('管理已停用绑定') }}</h2>
            <p>{{ context.status === 'unbound' ? $t('仅展示当前账号有权管理的项目。') : $t('当前项目：\u007b0\u007d', [context.project_name]) }}</p>
          </div>
          <a-button v-if="context.status === 'unbound' && context.can_bind" :icon="h(PlusOutlined)" @click="createProjectOpen = true">{{ $t('新建项目') }}</a-button>
        </div>

        <label class="field-label" for="binding-project">{{ $t('目标项目') }}</label>
        <a-select
          id="binding-project"
          v-model:value="selectedProjectId"
          class="project-select"
          :placeholder="$t('选择有编辑权限的项目')"
          :options="projects.map(item => ({ value: item.id, label: item.name }))"
          show-search
          option-filter-prop="label"
        />

        <template v-if="context.status === 'disabled'">
          <label class="field-label" for="binding-reason">{{ $t('变更原因') }}</label>
          <a-textarea id="binding-reason" v-model:value="reason" :rows="3" :maxlength="500" show-count />
        </template>

        <div class="form-actions">
          <a-button
            v-if="context.status === 'disabled' && context.can_rebind"
            :loading="submitting"
            @click="rebindNamespace"
          >{{ $t('改绑项目') }}</a-button>
          <a-button
            v-if="context.status === 'unbound' || context.can_change_status"
            type="primary"
            :icon="h(CheckCircleOutlined)"
            :loading="submitting"
            :disabled="!selectedProjectId"
            @click="context.status === 'unbound' ? bindNamespace() : enableBinding()"
          >{{ context.status === 'unbound' ? $t('确认绑定并进入工作台') : $t('启用绑定') }}</a-button>
        </div>
      </section>
    </template>

    <ProjectCreateModal v-model:open="createProjectOpen" @created="handleProjectCreated" />
    <a-drawer v-model:open="historyOpen" :title="$t('命名空间绑定操作记录')" width="min(520px, 92vw)">
      <a-spin :spinning="historyLoading">
        <a-empty v-if="!historyLoading && historyItems.length === 0" :description="$t('暂无操作记录')" />
        <a-timeline v-else>
          <a-timeline-item v-for="item in historyItems" :key="item.id">
            <strong>{{ item.action }}</strong>
            <p>{{ formatAppDateTime(item.created_at) }}</p>
            <span v-if="item.new_value?.reason">{{ item.new_value.reason }}</span>
          </a-timeline-item>
        </a-timeline>
      </a-spin>
    </a-drawer>
  </main>
</template>

<style scoped>
.entry-page { min-height: 100vh; background: #f5f7fa; color: #172033; }
.entry-header { min-height: 72px; display: flex; align-items: center; gap: 14px; padding: 0 32px; border-bottom: 1px solid #dfe4ea; background: #fff; }
.entry-header > div:nth-child(2) { min-width: 0; flex: 1; }
.entry-header h1 { margin: 0; font-size: 18px; font-weight: 650; }
.entry-header p { margin: 3px 0 0; color: #697386; font-size: 13px; }
.brand-mark { width: 36px; height: 36px; display: grid; place-items: center; border-radius: 6px; background: #1f6feb; color: #fff; font-size: 18px; }
.namespace-band { display: flex; align-items: center; gap: 40px; padding: 18px 32px; border-bottom: 1px solid #dfe4ea; background: #eef3f8; }
.namespace-band > div { min-width: 180px; display: grid; gap: 4px; }
.namespace-band span { color: #697386; font-size: 12px; }
.namespace-band strong { font-size: 15px; }
.namespace-actions { margin-left: auto; display: flex; align-items: center; gap: 8px; }
.namespace-actions :deep(.ant-tag) { margin: 0; }
.binding-form { width: min(720px, calc(100% - 40px)); margin: 36px auto; padding: 28px 0; }
.section-title { display: flex; align-items: flex-start; justify-content: space-between; gap: 20px; padding-bottom: 18px; border-bottom: 1px solid #dfe4ea; }
.section-title h2, .entry-state h2 { margin: 0; font-size: 17px; }
.section-title p, .entry-state p { margin: 6px 0 0; color: #697386; line-height: 1.65; }
.field-label { display: block; margin: 22px 0 8px; color: #3d4759; font-size: 13px; font-weight: 600; }
.project-select { width: 100%; }
.form-actions { display: flex; justify-content: flex-end; gap: 10px; margin-top: 24px; }
.entry-state { min-height: 360px; display: flex; flex-direction: column; align-items: center; justify-content: center; gap: 10px; padding: 32px; text-align: center; }
.entry-state > :first-child { color: #8a94a6; font-size: 30px; }
.error-state > :first-child { color: #c2413b; }
@media (max-width: 640px) {
  .entry-header { padding: 0 16px; }
  .namespace-band { align-items: flex-start; flex-direction: column; gap: 14px; padding: 16px; }
  .namespace-actions { margin-left: 0; }
  .section-title { flex-direction: column; }
  .form-actions { flex-wrap: wrap; }
}
</style>

<template>
  <a-drawer
    :open="open"
    :title="isEditing ? '编辑目标系统' : '添加目标系统'"
    placement="right"
    :width="'100%'"
    :mask="false"
    :closable="true"
    :body-style="{ padding: '16px 16px 0' }"
    root-class-name="sync-target-drawer"
    @close="close"
  >
    <a-form class="sync-target-install-form sync-target-install-form--panel" layout="vertical">
      <div class="sync-target-install-layout">
        <aside class="sync-target-install-aside">
          <section class="sync-target-type-picker">
            <header>
              <strong>目标类型</strong>
              <span>选择要接入的系统</span>
            </header>
            <div class="sync-target-type-cards" role="radiogroup" aria-label="目标类型">
              <button
                v-for="option in typeCards"
                :key="option.key"
                type="button"
                role="radio"
                :aria-checked="form.type === option.key"
                class="sync-target-type-card"
                :class="{ 'is-active': form.type === option.key }"
                :disabled="isEditing"
                @click="selectType(option.key)"
              >
                <span class="sync-target-type-card__top">
                  <span class="sync-target-type-card__badge">{{ option.badge }}</span>
                  <span class="sync-target-type-card__titles">
                    <strong>{{ option.label }}</strong>
                    <em>{{ option.category }}</em>
                  </span>
                  <CheckCircleFilled v-if="form.type === option.key" class="sync-target-type-card__check" />
                </span>
                <small>{{ option.description }}</small>
              </button>
            </div>
          </section>
        </aside>

        <div class="sync-target-install-main">
          <a-collapse v-model:activeKey="sectionKeys" ghost class="add-target-collapse">
            <a-collapse-panel key="connection" header="连接配置">
          <section class="sync-target-install-section sync-target-install-section--primary">
            <div class="sync-target-install-grid">
              <a-form-item class="field-span-12" label="目标名称" required>
                <a-input v-model:value="form.name" :placeholder="currentType.defaultName" />
              </a-form-item>

              <template v-if="isDatabase">
                <div v-if="platformCandidates.length" class="sync-target-platform-source">
                  <div class="sync-target-platform-source__text">
                    <strong>已自动读取当前平台数据来源</strong>
                    <span>{{ platformCandidates.length > 1 ? '当前平台配置了多个数据来源，请选择本次同步目标' : '主机、端口、数据库、账号与密码将自动使用平台配置，无需手工填写' }}</span>
                  </div>
                  <a-select
                    v-if="platformCandidates.length > 1"
                    :value="platformSourceId"
                    :options="platformCandidates.map(item => ({ value: item.source_id, label: `${item.label}（${item.host}:${item.port}/${item.database}）` }))"
                    style="width: 320px"
                    @change="selectPlatformSource"
                  />
                  <a-tag color="green">{{ currentPlatformSource?.label || '平台数据来源' }}</a-tag>
                </div>
                <a-form-item class="field-span-8" label="主机地址" required>
                  <a-input v-model:value="form.host" :disabled="platformAuto" placeholder="localhost 或数据库服务地址" />
                </a-form-item>
                <a-form-item class="field-span-4" label="端口" required>
                  <a-input v-model:value="form.port" :disabled="platformAuto" placeholder="5432" />
                </a-form-item>
                <a-form-item class="field-span-8" label="数据库名" :required="form.type !== 'dm'">
                  <a-input v-model:value="form.database" :disabled="platformAuto" placeholder="目标数据库" />
                </a-form-item>
                <a-form-item class="field-span-4" label="Schema">
                  <a-input v-model:value="form.schema" :disabled="platformAuto" placeholder="默认 Schema" />
                </a-form-item>
                <a-form-item class="field-span-6" label="用户名" required>
                  <a-input v-model:value="form.username" :disabled="platformAuto" autocomplete="username" />
                </a-form-item>
                <a-form-item class="field-span-6" label="密码" required>
                  <a-input-password v-model:value="form.password" :disabled="platformAuto" autocomplete="new-password" :placeholder="platformAuto ? '自动使用当前平台数据来源的密码' : (isEditing ? '留空沿用已保存值' : '')" />
                </a-form-item>
                <a-form-item v-if="form.type === 'mysql'" class="field-span-6" label="SSL">
                  <a-switch v-model:checked="form.ssl" />
                </a-form-item>
                <a-form-item v-else-if="form.type === 'postgresql'" class="field-span-6" label="SSL 模式">
                  <a-select v-model:value="form.sslmode" :options="sslModeOptions" />
                </a-form-item>
              </template>

              <template v-else-if="form.type === 'smart_qa'">
                <div class="add-target-platform-hint" style="grid-column: 1 / -1; display:flex; align-items:center; gap:8px; margin-bottom:2px;">
                  <a-button size="small" @click="useCurrentPlatform">使用当前平台</a-button>
                  <span style="color:#8c8c8c; font-size:12px;">自动填入本平台地址与当前登录账号，密码仍需填写一次</span>
                </div>
                <a-form-item class="field-span-8" label="问数系统地址" required>
                  <a-input v-model:value="form.endpoint" placeholder="https://..." />
                </a-form-item>
                <a-form-item class="field-span-4" label="登录账户" required>
                  <a-input v-model:value="form.username" autocomplete="username" />
                </a-form-item>
                <a-form-item class="field-span-6" label="登录密码" :required="!isEditing">
                  <a-input-password v-model:value="form.password" autocomplete="new-password" :placeholder="isEditing ? '留空沿用已保存值' : ''" />
                </a-form-item>
                <a-form-item class="field-span-6" label="业务域">
                  <div class="add-target-domain-row">
                    <a-select
                      v-model:value="form.domainId"
                      :options="domainOptions"
                      :loading="domainLoading"
                      allow-clear
                      show-search
                      option-filter-prop="label"
                      placeholder="可选；多域时必须选"
                      style="flex: 1 1 auto; min-width: 0;"
                    />
                    <a-button :loading="domainLoading" @click="fetchDomains">获取可选域</a-button>
                  </div>
                </a-form-item>
              </template>

              <template v-else>
                <a-form-item class="field-span-8" label="ONN 服务地址" required>
                  <a-input v-model:value="form.endpoint" placeholder="https://...:8080" />
                </a-form-item>
                <a-form-item class="field-span-4" label="租户 / 公司">
                  <a-input v-model:value="form.company" />
                </a-form-item>
                <a-form-item class="field-span-4" label="登录账户" required>
                  <a-input v-model:value="form.username" autocomplete="username" />
                </a-form-item>
                <a-form-item class="field-span-4" label="访问密钥" required>
                  <a-input-password v-model:value="form.password" autocomplete="new-password" :placeholder="isEditing ? '留空沿用已保存值' : ''" />
                </a-form-item>
                <a-form-item class="field-span-4" label="默认命名空间">
                  <a-input v-model:value="form.namespace" placeholder="可选" />
                </a-form-item>
              </template>
            </div>
          </section>
            </a-collapse-panel>

            <a-collapse-panel v-if="isDatabase" key="indexes" header="索引维护（可选）">
              <section class="sync-target-install-section">
                <div class="add-target-index-head">
                  <div>
                    <strong>数据同步完成后异步补外键方向索引</strong>
                    <span>主键与身份索引、唯一约束由建表保证；这里只给关系外键列补单列索引。索引失败不影响数据同步。</span>
                  </div>
                  <a-switch v-model:checked="form.indexMaintenance.enabled" />
                </div>
                <template v-if="form.indexMaintenance.enabled">
                  <div class="add-target-index-grid">
                    <a-form-item label="清理废弃索引">
                      <a-switch v-model:checked="form.indexMaintenance.prune" />
                      <p class="add-target-index-hint">只在全量同步且计划完整时生效，只删平台自己建的索引。</p>
                    </a-form-item>
                    <a-form-item v-if="form.type === 'dm'" label="允许离线删除（达梦）">
                      <a-switch v-model:checked="form.indexMaintenance.allowOfflineDrop" />
                      <p class="add-target-index-hint">达梦只有普通 DROP INDEX，会短暂锁表，建议只在维护窗口开启。</p>
                    </a-form-item>
                    <a-form-item label="锁等待上限（秒）">
                      <a-input-number
                        v-model:value="form.indexMaintenance.lockTimeoutSeconds"
                        :min="1"
                        :max="300"
                        style="width: 100%"
                      />
                    </a-form-item>
                    <a-form-item label="单条语句上限（秒）">
                      <a-input-number
                        v-model:value="form.indexMaintenance.statementTimeoutSeconds"
                        :min="60"
                        :max="86400"
                        style="width: 100%"
                      />
                    </a-form-item>
                  </div>
                </template>
              </section>
            </a-collapse-panel>

            <a-collapse-panel key="policy" header="同步策略（可选）">
              <div class="add-target-policy-head">
                <div>
                  <strong>跟随项目默认策略</strong>
                  <span>默认不覆盖；只有确实需要更严格的限制时才打开覆盖。</span>
                </div>
                <a-switch v-model:checked="policyFollowProject" :disabled="!projectPolicyEnabled && !isEditing" />
              </div>
              <a-alert
                v-if="!projectPolicyEnabled && !(isEditing && !policyFollowProject)"
                type="info"
                show-icon
                message="项目级自动同步未启用"
                description="当前项目默认策略是停用自动同步，目标级只能保持跟随。若要配置自动同步，请先在主工作台「项目变更监测策略 → 下游同步策略」启用。"
              />
              <template v-else-if="!policyFollowProject">
                <div class="add-target-policy-grid">
                  <a-form-item label="启用该目标同步">
                    <a-switch v-model:checked="policy.enabled" />
                  </a-form-item>
                  <a-form-item label="触发方式">
                    <a-select v-model:value="policy.trigger" :options="triggerOptions" />
                  </a-form-item>
                  <a-form-item label="同步模式">
                    <a-select v-model:value="policy.mode" :options="modeOptions" />
                  </a-form-item>
                  <a-form-item label="写入方式">
                    <a-select v-model:value="policy.writeMode" :options="writeModeOptions" />
                  </a-form-item>
                  <a-form-item label="删除策略">
                    <a-select v-model:value="policy.deleteMode" :options="deleteModeOptions" />
                  </a-form-item>
                  <a-form-item label="DDL 策略">
                    <a-select v-model:value="policy.ddlMode" :options="ddlModeOptions" />
                  </a-form-item>
                  <a-form-item label="批量行数">
                    <a-input-number v-model:value="policy.batchSize" :min="1" :max="100000" style="width: 100%" />
                  </a-form-item>
                  <a-form-item label="最大并发">
                    <a-input-number v-model:value="policy.maxParallelism" :min="1" :max="64" style="width: 100%" />
                  </a-form-item>
                  <a-form-item label="重试次数">
                    <a-input-number v-model:value="policy.retryMaxAttempts" :min="1" :max="10" style="width: 100%" />
                  </a-form-item>
                  <a-form-item label="重试间隔（秒）">
                    <a-input-number v-model:value="policy.retryBackoffSeconds" :min="1" :max="3600" style="width: 100%" />
                  </a-form-item>
                  <a-form-item label="幂等策略">
                    <a-select v-model:value="policy.idempotency" :options="idempotencyOptions" />
                  </a-form-item>
                  <a-form-item label="部分失败处理">
                    <a-select v-model:value="policy.partialFailure" :options="partialFailureOptions" />
                  </a-form-item>
                </div>
                <p class="add-target-policy-hint">
                  目标级策略只能比项目策略更严格（例如阻断删除、降低批量/并发）；放宽会被后端拒绝。保存/发布时仍会再次校验。
                </p>
              </template>
              <div v-else class="add-target-policy-follow">
                跟随项目：{{ projectPolicySummary }}
              </div>
            </a-collapse-panel>

            <a-collapse-panel key="advanced" header="高级参数（可选）">
              <a-alert
                v-if="form.type !== 'smart_qa'"
                type="info"
                show-icon
                class="add-target-advanced-note"
                message="问数语义是独立目标"
                description="数据 / 图谱目标不直接绑定问数系统；请单独添加「问数系统」目标，并在其连接配置里绑定业务域。这样数据发布和语义发布仍保持两条独立通道。"
              />
              <div v-if="pluginFields.length" class="add-target-advanced-grid">
                <a-form-item
                  v-for="field in pluginFields"
                  :key="field.key"
                  :label="field.label || field.key"
                  :required="field.required"
                  :class="{ 'field-span-12': field.type === 'boolean' || field.type === 'text' }"
                >
                  <a-input-password
                    v-if="field.secret || field.type === 'password'"
                    v-model:value="form.pluginConfig[field.key]"
                    :placeholder="field.placeholder || ''"
                  />
                  <a-switch
                    v-else-if="field.type === 'boolean'"
                    v-model:checked="form.pluginConfig[field.key]"
                  />
                  <a-input-number
                    v-else-if="field.type === 'integer' || field.type === 'number'"
                    v-model:value="form.pluginConfig[field.key]"
                    style="width: 100%"
                  />
                  <a-select
                    v-else-if="Array.isArray(field.options)"
                    v-model:value="form.pluginConfig[field.key]"
                    :options="field.options"
                  />
                  <a-input
                    v-else
                    v-model:value="form.pluginConfig[field.key]"
                    :placeholder="field.placeholder || ''"
                  />
                  <p v-if="field.help" class="add-target-field-help">{{ field.help }}</p>
                </a-form-item>
              </div>
              <a-empty v-else description="当前目标类型没有额外的插件参数；插件提供参数后会自动出现在这里。" />
              <p class="add-target-policy-hint">
                插件参数会写入目标 config / 加密 auth_config；问数业务域绑定在「连接配置」中维护，目标级同步策略在上一段配置。
              </p>
            </a-collapse-panel>
          </a-collapse>

          <section class="sync-target-install-section sync-target-install-section--compact">
            <div
              v-if="testMessage"
              class="sync-target-test-result"
              :class="`sync-target-test-result--${testStatus}`"
            >
              {{ testMessage }}
            </div>
            <p class="add-target-hint">
               连接信息保存后可在目标系统里测试并直接发起同步；问数语义请单独添加「问数系统」目标。
            </p>
          </section>
        </div>
      </div>
    </a-form>

    <template #footer>
      <div class="target-modal-footer">
        <a-button :loading="testing" @click="testConnection">测试连接</a-button>
        <div class="target-modal-footer-actions">
          <a-button @click="close">取消</a-button>
          <a-button type="primary" :loading="saving" @click="save">{{ isEditing ? '保存修改' : '保存配置' }}</a-button>
        </div>
      </div>
    </template>
  </a-drawer>
</template>

<script setup>
import { computed, reactive, ref, watch } from 'vue'
import { message } from 'ant-design-vue'
import { CheckCircleFilled } from '@ant-design/icons-vue'
import api from '@/api'
import request from '@/utils/request'
import { unwrap } from './v2Utils.js'

const props = defineProps({
  open: { type: Boolean, default: false },
  projectId: { type: [Number, String], default: null },
  hasTargets: { type: Boolean, default: false },
  target: { type: Object, default: null },
  /** 从「问数语义目标」等入口直接打开时预选目标类型 */
  presetType: { type: String, default: '' },
})
const emit = defineEmits(['update:open', 'saved'])
const isEditing = computed(() => Boolean(props.target?.id))
const platformCandidates = ref([])
const platformSourceId = ref('')
const currentPlatformSource = computed(() => platformCandidates.value.find(item => item.source_id === platformSourceId.value) || null)
const platformAuto = computed(() => isDatabase.value && Boolean(currentPlatformSource.value))

const TYPE_DEFINITIONS = [
  {
    key: 'postgresql',
    label: 'PostgreSQL',
    badge: 'PG',
    category: '数据库目标',
    description: '对象/关系数据写入 PostgreSQL 表',
    defaultName: 'PostgreSQL 数据目标',
    defaultPort: '5432',
    schema: 'public',
  },
  {
    key: 'mysql',
    label: 'MySQL',
    badge: 'MY',
    category: '数据库目标',
    description: '对象/关系数据写入 MySQL 表',
    defaultName: 'MySQL 数据目标',
    defaultPort: '3306',
    schema: '',
  },
  {
    key: 'dm',
    label: '达梦 DM',
    badge: 'DM',
    category: '数据库目标',
    description: '对象/关系数据写入达梦 DM8 表',
    defaultName: '达梦数据目标',
    defaultPort: '5236',
    schema: '',
  },
  {
    key: 'smart_qa',
    label: '问数系统',
    badge: '问数',
    category: '语义目标',
    description: 'ontomap / 业务术语 / 业务知识的推送目标',
    defaultName: '问数系统目标',
  },
  {
    key: 'm3',
    label: 'ONN / M3 图谱',
    badge: 'M3',
    category: '图谱目标',
    description: '图谱结构、命名空间与对象/关系数据',
    defaultName: 'ONN / M3 图谱目标',
  },
]

const sslModeOptions = [
  { label: '优先使用 SSL', value: 'prefer' },
  { label: '必须使用 SSL', value: 'require' },
  { label: '禁用 SSL', value: 'disable' },
  { label: '验证证书', value: 'verify-full' },
]

const form = reactive({
  type: 'postgresql',
  name: '',
  host: '',
  port: '5432',
  database: '',
  schema: 'public',
  username: '',
  password: '',
  ssl: false,
  sslmode: 'prefer',
  endpoint: '',
  company: '',
  namespace: '',
  domainId: '',
  pluginConfig: {},
  indexMaintenance: {
    enabled: true,
    prune: false,
    allowOfflineDrop: false,
    lockTimeoutSeconds: 5,
    statementTimeoutSeconds: 1800,
  },
})

function resetIndexMaintenance() {
  form.indexMaintenance.enabled = true
  form.indexMaintenance.prune = false
  form.indexMaintenance.allowOfflineDrop = false
  form.indexMaintenance.lockTimeoutSeconds = 5
  form.indexMaintenance.statementTimeoutSeconds = 1800
}

function applyIndexMaintenance(policy) {
  if (policy === false) {
    form.indexMaintenance.enabled = false
    return
  }
  if (!policy || typeof policy !== 'object') return
  form.indexMaintenance.enabled = policy.enabled !== false
  form.indexMaintenance.prune = policy.prune === true
  form.indexMaintenance.allowOfflineDrop = policy.allow_offline_drop === true
  form.indexMaintenance.lockTimeoutSeconds = Number(policy.lock_timeout_seconds) || 5
  form.indexMaintenance.statementTimeoutSeconds = Number(policy.statement_timeout_seconds) || 1800
}

function buildIndexMaintenance() {
  if (!form.indexMaintenance.enabled) return { enabled: false }
  // 自定义索引的声明点放在本体层（属性/类的可筛选声明），目标配置里不再接受物理列名。
  const policy = {
    enabled: true,
    prune: Boolean(form.indexMaintenance.prune),
    lock_timeout_seconds: Number(form.indexMaintenance.lockTimeoutSeconds) || 5,
    statement_timeout_seconds: Number(form.indexMaintenance.statementTimeoutSeconds) || 1800,
  }
  if (form.type === 'dm') policy.allow_offline_drop = Boolean(form.indexMaintenance.allowOfflineDrop)
  return policy
}

const sectionKeys = ref(['connection'])
const targetPlugins = ref([])
const projectPolicy = ref(null)
const projectPolicyLoading = ref(false)
const policyFollowProject = ref(true)
const policy = reactive({
  enabled: false,
  trigger: 'manual',
  mode: 'incremental',
  writeMode: 'upsert',
  deleteMode: 'block',
  ddlMode: 'review',
  batchSize: 1000,
  maxParallelism: 1,
  retryMaxAttempts: 3,
  retryBackoffSeconds: 10,
  idempotency: 'source_key_and_revision',
  partialFailure: 'pause_and_review',
})

const triggerOptions = [
  { label: '手工触发', value: 'manual' },
  { label: '变更确认后触发', value: 'on_change_approved' },
  { label: '按计划触发', value: 'scheduled' },
]
const modeOptions = [
  { label: '增量', value: 'incremental' },
  { label: '全量', value: 'full' },
  { label: '全量 + 增量', value: 'full_incremental' },
]
const writeModeOptions = [
  { label: 'Upsert（按主键覆盖）', value: 'upsert' },
  { label: 'Append（只追加）', value: 'append' },
]
const deleteModeOptions = [
  { label: '阻断删除', value: 'block' },
  { label: '软删除（需目标能力）', value: 'soft_delete' },
  { label: '软删除/墓碑（需目标能力）', value: 'tombstone' },
]
const ddlModeOptions = [
  { label: '阻断 DDL', value: 'block' },
  { label: '人工复核', value: 'review' },
  { label: '自动 DDL（需目标能力）', value: 'auto' },
  { label: '仅生成 DDL', value: 'ddl_only' },
]
const idempotencyOptions = [
  { label: '来源主键 + 修订号', value: 'source_key_and_revision' },
  { label: '来源主键', value: 'source_key' },
  { label: '目标系统原生幂等', value: 'target_native' },
]
const partialFailureOptions = [
  { label: '暂停并复核', value: 'pause_and_review' },
  { label: '失败后重试', value: 'retry' },
]

const STANDARD_CONFIG_KEYS = new Set([
  'host', 'port', 'database', 'schema', 'username', 'password', 'ssl', 'sslmode',
  'endpoint', 'company', 'namespace', 'domain_id', 'category', 'description',
  'business_access_mode', 'backend_url', 'business_proxy_base',
])
const projectPolicyValue = computed(() => {
  const raw = projectPolicy.value || {}
  return raw.policy && typeof raw.policy === 'object' ? raw.policy : raw
})
const projectPolicyEnabled = computed(() => Boolean(projectPolicyValue.value?.enabled))
const projectPolicySummary = computed(() => {
  const base = projectPolicyValue.value
  if (!base) return projectPolicyLoading.value ? '读取中…' : '未读取到项目策略'
  return [
    base.enabled ? '启用' : '停用',
    `触发 ${triggerOptions.find(item => item.value === base.trigger)?.label || base.trigger || '-'}`,
    `模式 ${modeOptions.find(item => item.value === base.mode)?.label || base.mode || '-'}`,
    `删除 ${deleteModeOptions.find(item => item.value === base.delete_mode)?.label || base.delete_mode || '-'}`,
  ].join(' · ')
})
const pluginFields = computed(() => {
  const plugin = targetPlugins.value.find(item => item.target_type === form.type)
  const schema = plugin?.config_schema
  if (!schema || typeof schema !== 'object') return []
  return Object.entries(schema)
    .filter(([key]) => !STANDARD_CONFIG_KEYS.has(key))
    .map(([key, field]) => ({ key, ...(field || {}) }))
})

const typeCards = computed(() => TYPE_DEFINITIONS)
const currentType = computed(() => TYPE_DEFINITIONS.find(item => item.key === form.type) || TYPE_DEFINITIONS[0])
const isDatabase = computed(() => ['postgresql', 'mysql', 'dm'].includes(form.type))

function useCurrentPlatform() {
  const origin = String(window?.location?.origin || '').trim()
  if (!origin) return
  form.endpoint = origin
  try {
    const raw = window.localStorage.getItem('data_agent_user')
    const user = raw ? JSON.parse(raw) : null
    const login = user?.username || user?.loginCode || user?.login || ''
    if (login) form.username = login
  } catch {
    // 读不到平台用户时只填地址，账号仍由用户补
  }
}

const domainOptions = ref([])
const domainLoading = ref(false)
const testing = ref(false)
const saving = ref(false)
const testStatus = ref('idle')
const testMessage = ref('')

function reset(type = 'postgresql', target = null) {
  const targetType = target?.target_type === 'onn' ? 'm3' : (target?.target_type || type)
  const definition = TYPE_DEFINITIONS.find(item => item.key === targetType) || TYPE_DEFINITIONS[0]
  const config = target?.config || {}
  const auth = target?.auth_config || {}
  form.type = definition.key
  form.name = target?.name || definition.defaultName
  form.host = ''
  form.port = definition.defaultPort || ''
  form.database = ''
  form.schema = definition.schema || ''
  form.username = ''
  form.password = ''
  form.ssl = false
  form.sslmode = 'prefer'
  form.endpoint = ''
  form.company = ''
  form.namespace = ''
  form.domainId = ''
  form.pluginConfig = {}
  resetIndexMaintenance()
  if (target) {
    form.name = target.name || definition.defaultName
    if (isDatabase.value) {
      form.host = config.host || ''
      form.port = String(config.port || definition.defaultPort || '')
      form.database = config.database || ''
      form.schema = config.schema || ''
      form.ssl = Boolean(config.ssl)
      form.sslmode = config.sslmode || 'prefer'
      applyIndexMaintenance(config.index_maintenance)
    } else {
      form.endpoint = target.endpoint || config.host || ''
      form.company = config.company || auth.company || ''
      form.namespace = config.namespace || ''
      form.domainId = config.domain_id || auth.domain_id || ''
    }
    form.username = auth.username || auth.user || ''
    form.password = ''
  }
  domainOptions.value = []
  sectionKeys.value = ['connection']
  policyFollowProject.value = target ? !(target.sync_execution_policy?.policy && target.sync_execution_policy?.configured) : true
  applyProjectPolicyDefaults()
  if (target && !policyFollowProject.value) applyTargetPolicyDefaults(target)
  applyPluginDefaults()
  testStatus.value = 'idle'
  testMessage.value = ''
}

function applyTargetPolicyDefaults(target) {
  const current = target?.sync_execution_policy?.policy
  if (!current || typeof current !== 'object') return
  policy.enabled = Boolean(current.enabled)
  policy.trigger = current.trigger || 'manual'
  policy.mode = current.mode || 'incremental'
  policy.writeMode = current.write_mode || 'upsert'
  policy.deleteMode = current.delete_mode || 'block'
  policy.ddlMode = current.ddl_mode || 'review'
  policy.batchSize = Number(current.batch_size || 1000)
  policy.maxParallelism = Number(current.max_parallelism || 1)
  policy.retryMaxAttempts = Number(current.retry?.max_attempts || 3)
  policy.retryBackoffSeconds = Number(current.retry?.backoff_seconds || 10)
  policy.idempotency = current.idempotency || 'source_key_and_revision'
  policy.partialFailure = current.partial_failure || 'pause_and_review'
}

function applyProjectPolicyDefaults() {
  const base = projectPolicyValue.value
  if (!base) return
  if (isEditing.value && !policyFollowProject.value) return
  policy.enabled = Boolean(base.enabled)
  policy.trigger = base.trigger || 'manual'
  policy.mode = base.mode || 'incremental'
  policy.writeMode = base.write_mode || 'upsert'
  policy.deleteMode = base.delete_mode || 'block'
  policy.ddlMode = base.ddl_mode || 'review'
  policy.batchSize = Number(base.batch_size || 1000)
  policy.maxParallelism = Number(base.max_parallelism || 1)
  policy.retryMaxAttempts = Number(base.retry?.max_attempts || 3)
  policy.retryBackoffSeconds = Number(base.retry?.backoff_seconds || 10)
  policy.idempotency = base.idempotency || 'source_key_and_revision'
  policy.partialFailure = base.partial_failure || 'pause_and_review'
}

function applyPluginDefaults() {
  const plugin = targetPlugins.value.find(item => item.target_type === form.type)
  const schema = plugin?.config_schema || {}
  const existingConfig = props.target?.config || {}
  const next = {}
  for (const [key, field] of Object.entries(schema)) {
    if (STANDARD_CONFIG_KEYS.has(key)) continue
    if (isEditing.value) {
      if (Object.prototype.hasOwnProperty.call(existingConfig, key)) next[key] = existingConfig[key]
    } else if (field && Object.prototype.hasOwnProperty.call(field, 'default')) {
      next[key] = field.default
    }
  }
  form.pluginConfig = next
}

async function loadProjectPolicy() {
  if (!props.projectId) return
  projectPolicyLoading.value = true
  try {
    const response = await request({
      url: `/v1/projects/${props.projectId}/sync-execution-policy`,
      method: 'get',
      silentError: true,
    })
    projectPolicy.value = unwrap(response) || response || null
    applyProjectPolicyDefaults()
  } catch {
    projectPolicy.value = null
  } finally {
    projectPolicyLoading.value = false
  }
}

async function loadTargetPlugins() {
  try {
    const response = await api.application.getTargetPlugins()
    const data = unwrap(response)
    targetPlugins.value = Array.isArray(data?.items) ? data.items : (Array.isArray(data) ? data : [])
    applyPluginDefaults()
  } catch {
    targetPlugins.value = []
  }
}

function buildTargetPolicy() {
  const base = projectPolicyValue.value || {}
  return {
    enabled: Boolean(policy.enabled),
    trigger: policy.trigger,
    schedule_interval_seconds: Number(base.schedule_interval_seconds || 300),
    max_batches_per_run: Number(base.max_batches_per_run || 20),
    mode: policy.mode,
    target_keys: Array.isArray(base.target_keys) ? base.target_keys : [],
    stale_source_behavior: base.stale_source_behavior || 'block',
    stale_mapping_behavior: base.stale_mapping_behavior || 'block',
    write_mode: policy.writeMode,
    delete_mode: policy.deleteMode,
    ddl_mode: policy.ddlMode,
    batch_size: Number(policy.batchSize || 1),
    max_parallelism: Number(policy.maxParallelism || 1),
    retry: {
      max_attempts: Number(policy.retryMaxAttempts || 1),
      backoff_seconds: Number(policy.retryBackoffSeconds || 1),
    },
    idempotency: policy.idempotency,
    partial_failure: policy.partialFailure,
    require_release_validation: true,
    ontology_change: base.ontology_change || { auto_sync: false, auto_scope: 'additive_only' },
  }
}

function selectType(type) {
  if (type === form.type) return
  reset(type)
  applyPluginDefaults()
  void loadPlatformCandidates()
}

function close() {
  emit('update:open', false)
}

function validate() {
  if (!String(form.name || '').trim()) return '请填写目标名称'
  if (isDatabase.value) {
    if (!String(form.host || '').trim()) return '请填写主机地址'
    if (!String(form.port || '').trim()) return '请填写端口'
    if (form.type !== 'dm' && !String(form.database || '').trim()) return '请填写数据库名'
  } else if (!String(form.endpoint || '').trim()) {
    return form.type === 'smart_qa' ? '请填写问数系统地址' : '请填写 ONN 服务地址'
  }
  if (!String(form.username || '').trim()) return '请填写用户名/登录账户'
  if (!isEditing.value && !platformAuto.value && !String(form.password || '').trim()) return '请填写密码/访问密钥'
  for (const field of pluginFields.value) {
    if (!field.required) continue
    if (isEditing.value && field.secret) continue
    const value = form.pluginConfig?.[field.key]
    if (value === undefined || value === null || value === '') {
      return `请填写「${field.label || field.key}」`
    }
  }
  return ''
}

function buildPayload() {
  const type = form.type
  const existing = props.target || null
  const existingConfig = existing?.config || {}
  const existingAuth = existing?.auth_config || {}
  const targetKey = existing?.target_key || `${type}_${Date.now().toString(36)}${Math.random().toString(36).slice(2, 6)}`
  const base = {
    target_key: targetKey,
    name: String(form.name || '').trim() || currentType.value.defaultName,
    target_type: type,
    auth_type: existing?.auth_type || 'basic',
    is_primary: existing ? Boolean(existing.is_primary) : !props.hasTargets,
    is_active: existing ? existing.is_active !== false : true,
  }

  const pluginPublicConfig = {}
  const pluginAuthConfig = {}
  for (const field of pluginFields.value) {
    const value = form.pluginConfig?.[field.key]
    if (value === undefined || value === null || value === '') continue
    if (field.secret) pluginAuthConfig[field.key] = value
    else pluginPublicConfig[field.key] = value
  }
  const policyEnabled = !policyFollowProject.value && (projectPolicyEnabled.value || Boolean(existing))
  const syncPolicy = policyEnabled ? buildTargetPolicy() : null

  const attachExtras = (payload) => {
    const config = {
      ...existingConfig,
      ...(payload.config || {}),
      ...pluginPublicConfig,
    }
    if (existing && policyFollowProject.value) delete config.sync_execution_policy
    if (syncPolicy) config.sync_execution_policy = syncPolicy
    return {
      ...payload,
      auth_config: { ...existingAuth, ...(payload.auth_config || {}), ...pluginAuthConfig },
      config,
      ...(policyEnabled && projectPolicyValue.value
        ? { project_policy: projectPolicyValue.value }
        : {}),
    }
  }

  if (type === 'smart_qa') {
    return attachExtras({
      ...base,
      endpoint: String(form.endpoint || '').trim().replace(/\/$/, ''),
      auth_config: { username: form.username, user: form.username, password: form.password },
      config: {
        category: 'application',
        host: String(form.endpoint || '').trim().replace(/\/$/, ''),
        business_access_mode: 'auto',
        ...(String(form.domainId || '').trim() ? { domain_id: String(form.domainId).trim() } : {}),
        description: '项目问数系统，用于 ontomap、业务术语和业务知识同步',
      },
    })
  }
  if (type === 'm3') {
    return attachExtras({
      ...base,
      endpoint: String(form.endpoint || '').trim(),
      auth_config: {
        username: form.username,
        user: form.username,
        password: form.password,
        company: form.company,
      },
      config: {
        category: 'application',
        host: String(form.endpoint || '').trim(),
        ...(String(form.namespace || '').trim() ? { namespace: String(form.namespace).trim() } : {}),
      },
    })
  }
  return attachExtras({
    ...base,
    endpoint: `${form.host}:${form.port}`,
    auth_config: { username: form.username, password: form.password },
    config: {
      category: 'database',
      host: form.host,
      port: Number(form.port) || Number(currentType.value.defaultPort) || 5432,
      database: form.database,
      schema: form.schema,
      ...(type === 'mysql' ? { ssl: Boolean(form.ssl) } : {}),
      ...(type === 'postgresql' ? { sslmode: form.sslmode } : {}),
      ...(platformAuto.value ? { use_platform_datasource: true, platform_source_id: platformSourceId.value } : {}),
      index_maintenance: buildIndexMaintenance(),
    },
  })
}

function buildCredentialAwarePayload() {
  const payload = buildPayload()
  if (isEditing.value) payload.target_id = Number(props.target.id)
  return payload
}

async function testConnection() {
  const invalid = validate()
  if (invalid) {
    testStatus.value = 'failed'
    testMessage.value = invalid
    return
  }
  testing.value = true
  testStatus.value = 'testing'
  testMessage.value = '正在测试连接...'
  try {
    const payload = await api.application.testTargetPayload(props.projectId, buildCredentialAwarePayload())
    const result = unwrap(payload) || {}
    testStatus.value = String(result.status || 'success').toLowerCase() === 'success' ? 'success' : 'failed'
    testMessage.value = [
      testStatus.value === 'success' ? '连接测试通过' : '连接测试未通过',
      result.latency_ms ? `耗时 ${result.latency_ms}ms` : '',
      result.note || '',
    ].filter(Boolean).join('；')
  } catch (error) {
    testStatus.value = 'failed'
    testMessage.value = error?.message || '连接测试失败'
  } finally {
    testing.value = false
  }
}

async function save() {
  const invalid = validate()
  if (invalid) {
    testStatus.value = 'failed'
    testMessage.value = invalid
    return
  }
  saving.value = true
  try {
    const payload = buildPayload()
    if (isEditing.value) {
      await api.application.updateTarget(props.projectId, props.target.id, payload)
      message.success('目标已更新')
    } else {
      await api.application.createTarget(props.projectId, payload)
      message.success('目标已创建')
    }
    emit('saved')
    close()
  } catch (error) {
    testStatus.value = 'failed'
    testMessage.value = error?.message || '目标创建失败'
  } finally {
    saving.value = false
  }
}

async function fetchDomains() {
  if (!String(form.endpoint || '').trim() || !String(form.username || '').trim()) {
    message.warning('请先填写问数系统地址和登录账户')
    return
  }
  if (!String(form.password || '').trim() && !isEditing.value) {
    message.warning('新增目标获取可选业务域需要登录密码')
    return
  }
  domainLoading.value = true
  try {
    const payload = buildCredentialAwarePayload()
    const result = unwrap(await request({
      url: '/v1/application/smartqa/domains/available',
      method: 'POST',
      projectId: props.projectId,
      params: { project_id: props.projectId },
      data: payload,
      silentError: true,
    }))
    const items = Array.isArray(result?.items) ? result.items : []
    domainOptions.value = items.map(item => ({
      value: String(item.id),
      label: item.name ? `${item.name}（${item.id}）` : String(item.id),
    }))
    if (items.length === 1 && !form.domainId) form.domainId = String(items[0].id)
    if (!items.length) message.info('该账号下没有返回可选业务域')
  } catch (error) {
    message.error(error?.message || '获取可选业务域失败')
  } finally {
    domainLoading.value = false
  }
}

async function loadPlatformCandidates() {
  platformCandidates.value = []
  platformSourceId.value = ''
  if (!isDatabase.value || !props.projectId || form.type === 'dm') return
  try {
    const result = unwrap(await request({
      url: '/v1/application/targets/platform-datasource',
      method: 'get',
      projectId: props.projectId,
      params: { project_id: props.projectId, target_type: form.type },
      silentError: true,
    }))
    const items = Array.isArray(result?.candidates) ? result.candidates : (Array.isArray(result?.items) ? result.items : [])
    platformCandidates.value = items
    const preferred = props.target?.config?.platform_source_id
    const chosen = items.find(item => item.source_id === preferred) || items[0]
    if (chosen) selectPlatformSource(chosen.source_id)
  } catch {
    platformCandidates.value = []
  }
}

function selectPlatformSource(sourceId) {
  const candidate = platformCandidates.value.find(item => item.source_id === sourceId)
  if (!candidate) return
  platformSourceId.value = candidate.source_id
  form.host = candidate.host
  form.port = String(candidate.port)
  form.database = candidate.database
  form.schema = candidate.schema || ''
  form.username = candidate.username || ''
  form.password = ''
  if (!isEditing.value) form.name = candidate.label || `平台数据来源 · ${candidate.database}`
  testStatus.value = 'idle'
  testMessage.value = ''
}

watch(() => props.open, (open) => {
  if (open) {
    reset(props.target?.target_type || props.presetType || 'postgresql', props.target)
    loadProjectPolicy()
    loadTargetPlugins()
    void loadPlatformCandidates()
  }
})
</script>

<style scoped>
.sync-target-install-form {
  margin-top: 2px;
}
.sync-target-install-layout {
  display: grid;
  grid-template-columns: minmax(220px, 260px) minmax(0, 1fr);
  gap: 16px;
  max-height: min(72vh, 700px);
  overflow-y: auto;
  padding-right: 2px;
}
.sync-target-install-aside {
  display: grid;
  align-content: start;
  gap: 14px;
  min-width: 0;
}
.sync-target-type-picker {
  display: grid;
  gap: 8px;
}
.sync-target-type-picker > header {
  display: grid;
  gap: 2px;
}
.sync-target-type-picker > header strong {
  color: #0f172a;
  font-size: 14px;
  font-weight: 700;
}
.sync-target-type-picker > header span {
  color: #64748b;
  font-size: 12px;
}
.sync-target-type-cards {
  display: grid;
  grid-template-columns: 1fr;
  gap: 8px;
}
.sync-target-type-card {
  display: grid;
  gap: 6px;
  align-content: start;
  padding: 10px 12px;
  border: 1px solid #e2e8f0;
  border-radius: 10px;
  background: #ffffff;
  text-align: left;
  cursor: pointer;
  transition: border-color 0.15s ease, box-shadow 0.15s ease, background 0.15s ease;
}
.sync-target-type-card:hover:not(:disabled) {
  border-color: #a5b4fc;
  box-shadow: 0 6px 16px rgba(79, 70, 229, 0.12);
}
.sync-target-type-card.is-active,
.sync-target-type-card.is-active:hover {
  border-color: #4f46e5;
  background: #eef2ff;
  box-shadow: 0 6px 16px rgba(79, 70, 229, 0.16);
}
.sync-target-type-card__top {
  display: flex;
  align-items: center;
  gap: 10px;
}
.sync-target-type-card__badge {
  flex: 0 0 auto;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  min-width: 32px;
  height: 28px;
  padding: 0 6px;
  border-radius: 8px;
  background: #e0e7ff;
  color: #4338ca;
  font-size: 11px;
  font-weight: 800;
  letter-spacing: 0.5px;
}
.sync-target-type-card.is-active .sync-target-type-card__badge {
  background: #4f46e5;
  color: #ffffff;
}
.sync-target-type-card__titles {
  display: grid;
  min-width: 0;
}
.sync-target-type-card__titles strong {
  color: #0f172a;
  font-size: 13px;
  font-weight: 700;
}
.sync-target-type-card__titles em {
  color: #64748b;
  font-size: 11px;
  font-style: normal;
}
.sync-target-type-card__check {
  margin-left: auto;
  color: #4f46e5;
  font-size: 16px;
}
.sync-target-type-card small {
  color: #475569;
  font-size: 11.5px;
  line-height: 1.5;
}
.sync-target-install-main {
  display: grid;
  align-content: start;
  gap: 10px;
  min-width: 0;
}
.sync-target-install-section {
  min-width: 0;
  padding: 12px 14px 6px;
  border: 1px solid rgba(226, 232, 240, 0.9);
  border-radius: 12px;
  background: #fff;
}
.sync-target-install-section--compact {
  padding-block: 10px 12px;
}
.sync-target-platform-source {
  grid-column: span 12;
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px 12px;
  padding: 10px 12px;
  border-radius: 10px;
  background: #f0fdf4;
  color: #166534;
}
.sync-target-platform-source__text {
  display: grid;
  gap: 2px;
  flex: 1 1 260px;
  min-width: 0;
}
.sync-target-platform-source__text span {
  font-size: 12px;
  color: #4d7c5f;
}
.sync-target-install-grid {
  display: grid;
  grid-template-columns: repeat(12, minmax(0, 1fr));
  column-gap: 10px;
  row-gap: 2px;
}
.sync-target-install-grid :deep(.ant-form-item) {
  min-width: 0;
  margin-bottom: 8px;
}
.sync-target-install-form :deep(.ant-form-item) {
  margin-bottom: 10px;
}
.sync-target-install-form :deep(.ant-form-item-label) {
  padding-bottom: 3px;
}
.sync-target-install-form :deep(.ant-form-item-label > label) {
  height: 20px;
  color: #1f2937;
  font-size: 13px;
  font-weight: 650;
}
.sync-target-install-form :deep(.ant-form-item-label > label::after) {
  display: none;
}
.sync-target-install-form :deep(.ant-input),
.sync-target-install-form :deep(.ant-input-affix-wrapper),
.sync-target-install-form :deep(.ant-select-selector) {
  min-height: 36px;
  border-color: rgba(203, 213, 225, 0.94);
  border-radius: 9px;
  background: rgba(255, 255, 255, 0.92);
  box-shadow: 0 1px 0 rgba(15, 23, 42, 0.02);
  transition: border-color 0.16s ease, box-shadow 0.16s ease, background-color 0.16s ease;
}
.sync-target-install-form :deep(.ant-input:hover),
.sync-target-install-form :deep(.ant-input-affix-wrapper:hover),
.sync-target-install-form :deep(.ant-select-selector:hover) {
  border-color: rgba(129, 140, 248, 0.72);
}
.sync-target-install-form :deep(.ant-input:focus),
.sync-target-install-form :deep(.ant-input-focused),
.sync-target-install-form :deep(.ant-input-affix-wrapper-focused),
.sync-target-install-form :deep(.ant-select-focused .ant-select-selector) {
  border-color: #818cf8;
  box-shadow: 0 0 0 3px rgba(129, 140, 248, 0.14);
  background: #fff;
}
.sync-target-install-form :deep(.ant-input-affix-wrapper .ant-input) {
  min-height: 0;
  border: 0;
  border-radius: 0;
  background: transparent;
  box-shadow: none;
}
.add-target-domain-row {
  display: flex;
  align-items: center;
  gap: 8px;
  min-width: 0;
}
.sync-target-test-result {
  margin-bottom: 10px;
  padding: 8px 10px;
  border: 1px solid #e0e7ff;
  border-radius: 8px;
  background: #eef2ff;
  color: #4f46e5;
  font-size: 13px;
  line-height: 20px;
}
.sync-target-test-result--success {
  border-color: #bbf7d0;
  background: #f0fdf4;
  color: #15803d;
}
.sync-target-test-result--failed {
  border-color: #fecaca;
  background: #fef2f2;
  color: #dc2626;
}
.sync-target-test-result--testing {
  border-color: #c7d2fe;
  background: #eef2ff;
  color: #4f46e5;
}
.target-modal-footer {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
}
.target-modal-footer-actions {
  display: flex;
  align-items: center;
  gap: 8px;
}
.add-target-collapse {
  margin-bottom: 4px;
}
.add-target-collapse :deep(.ant-collapse-item) {
  border-bottom: 1px solid #eef2f7;
}
.add-target-collapse :deep(.ant-collapse-header) {
  padding: 9px 4px;
  color: #334155;
  font-size: 12.5px;
  font-weight: 600;
}
.add-target-collapse :deep(.ant-collapse-content-box) {
  padding: 4px 4px 12px;
}
.add-target-policy-head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 12px;
  margin-bottom: 10px;
}
.add-target-policy-head div {
  display: flex;
  flex-direction: column;
  gap: 2px;
}
.add-target-policy-head strong {
  color: #111827;
  font-size: 12.5px;
}
.add-target-policy-head span {
  color: #94a3b8;
  font-size: 11px;
  line-height: 1.6;
}
.add-target-policy-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 0 12px;
}
.add-target-policy-grid :deep(.ant-form-item) {
  margin-bottom: 10px;
}
.add-target-policy-hint {
  margin: 2px 0 0;
  color: #94a3b8;
  font-size: 11px;
  line-height: 1.6;
}
.add-target-policy-follow {
  padding: 9px 10px;
  border-radius: 8px;
  background: #f8fafc;
  color: #64748b;
  font-size: 11px;
  line-height: 1.6;
}
.add-target-advanced-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 0 12px;
}
.add-target-advanced-grid :deep(.ant-form-item) {
  margin-bottom: 10px;
}
.add-target-field-help {
  margin: 3px 0 0;
  color: #94a3b8;
  font-size: 10.5px;
  line-height: 1.55;
}
.add-target-advanced-note {
  margin-bottom: 8px;
}
@media (max-width: 820px) {
  .sync-target-install-layout {
    grid-template-columns: 1fr;
  }
  .sync-target-type-cards {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
  .add-target-policy-grid,
  .add-target-advanced-grid {
    grid-template-columns: 1fr;
  }
}
.add-target-hint {
  margin: 0;
  color: #94a3b8;
  font-size: 12px;
  line-height: 1.7;
}
.field-span-4 {
  grid-column: span 4;
}
.field-span-6 {
  grid-column: span 6;
}
.field-span-8 {
  grid-column: span 8;
}
.field-span-12 {
  grid-column: 1 / -1;
}
@media (max-width: 760px) {
  .sync-target-install-layout {
    grid-template-columns: 1fr;
  }
  .field-span-4,
  .field-span-6,
  .field-span-8,
  .field-span-12 {
    grid-column: 1 / -1;
  }
}
.add-target-index-head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 12px;
  margin-bottom: 12px;
}
.add-target-index-head strong {
  display: block;
  color: #1e293b;
  font-size: 13px;
}
.add-target-index-head span {
  display: block;
  margin-top: 4px;
  color: #94a3b8;
  font-size: 12px;
  line-height: 1.7;
}
.add-target-index-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 8px 16px;
}
.add-target-index-hint {
  margin: 4px 0 0;
  color: #94a3b8;
  font-size: 12px;
  line-height: 1.6;
}
@media (max-width: 760px) {
  .add-target-index-grid {
    grid-template-columns: 1fr;
  }
}

/* 面板内抽屉：宽度跟随面板，内容限宽居中，避免与面板底色形成多层灰 */
.sync-target-install-form--panel {
  max-width: 960px;
  margin: 0 auto;
}
:deep(.sync-target-drawer .ant-drawer-body) {
  background: #fff;
}
:deep(.sync-target-drawer .ant-drawer-header) {
  border-bottom: 1px solid #e3e3e3;
}
</style>

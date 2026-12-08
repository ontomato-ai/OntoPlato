<script setup>
import { computed, ref, watch } from 'vue'
import {
  ApiOutlined,
  CheckCircleOutlined,
  CopyOutlined,
  ExclamationCircleOutlined,
  ReloadOutlined,
} from '@ant-design/icons-vue'
import { message } from 'ant-design-vue'
import { formatAppDateTime } from '@/utils/time.js'
import { publishedOntologyVersions } from '../api/ontologyManagerApi.js'
import { createOntologyTablePagination } from '../domain/ontologyManagerUi.js'
import { t } from '@/i18n'

const props = defineProps({
  catalog: { type: Object, default: null },
  error: { type: String, default: '' },
  loading: { type: Boolean, default: false },
  versions: { type: Array, default: () => [] },
  selectedVersionId: { type: [Number, String], default: null },
  navigationMode: { type: String, default: 'internal' },
  kindFilter: { type: String, default: 'all' },
  stateFilter: { type: String, default: 'all' },
})
const emit = defineEmits([
  'refresh',
  'version-change',
  'open-run',
  'open-guide',
  'update:kindFilter',
  'update:stateFilter',
])

const search = ref('')
const internalKindFilter = ref('all')
const internalStateFilter = ref('all')
const detailOpen = ref(false)
const selectedService = ref(null)
const selectedKindFilter = computed({
  get: () => props.navigationMode === 'external' ? props.kindFilter : internalKindFilter.value,
  set: value => {
    internalKindFilter.value = value
    emit('update:kindFilter', value)
  },
})
const selectedStateFilter = computed({
  get: () => props.navigationMode === 'external' ? props.stateFilter : internalStateFilter.value,
  set: value => {
    internalStateFilter.value = value
    emit('update:stateFilter', value)
  },
})

const publishedVersions = computed(() => publishedOntologyVersions(props.versions))
const services = computed(() => Array.isArray(props.catalog?.services) ? props.catalog.services : [])
const filteredServices = computed(() => {
  const term = search.value.trim().toLowerCase()
  return services.value.filter(item => {
    if (selectedKindFilter.value !== 'all' && item.kind !== selectedKindFilter.value) return false
    if (selectedStateFilter.value === 'callable' && !item.callable) return false
    if (selectedStateFilter.value === 'blocked' && item.callable) return false
    if (!term) return true
    return [item.display_name, item.key, item.entity_key, item.description]
      .some(value => String(value || '').toLowerCase().includes(term))
  })
})
const summary = computed(() => props.catalog?.summary || {})
const release = computed(() => props.catalog?.release || {})
const hasOnlyDataServices = computed(() => (
  Boolean(props.catalog)
  && Number(summary.value.capability_count || 0) === 0
  && Number(summary.value.data_service_count || 0) > 0
))
const dataServiceRows = computed(() => {
  if (!props.catalog || !Number(summary.value.data_service_count || 0)) return []
  const rows = []
  const packageService = services.value.find(item => item.kind === 'data' && item.key === 'registry_package')
  const mcpService = services.value.find(item => item.kind === 'data' && item.key === 'mcp_gateway')
  if (props.catalog.catalog_endpoint) {
    rows.push({
      key: 'rest-catalog',
      name: 'REST 服务目录',
      description: t('读取能力、版本和调用约束'),
      endpoint: props.catalog.catalog_endpoint,
      scope: 'ontology.services.read',
    })
  }
  if (packageService?.endpoint) {
    rows.push({
      key: 'registry-package',
      name: '本体语义版本包',
      description: t('对象、属性、关系与映射契约（只读快照）'),
      endpoint: packageService.endpoint,
      scope: 'ontology.registry.read',
    })
  }
  if (mcpService?.endpoint) {
    rows.push({
      key: 'mcp',
      name: 'MCP 数据接入',
      description: t('AI 应用按 MCP 协议读取资源并调用能力'),
      endpoint: mcpService.endpoint,
      scope: 'ontology.services.read / invoke',
    })
  }
  return rows
})
const servicePagination = createOntologyTablePagination(t('项服务'))

function statusMeta(value) {
  const status = String(value || '').toLowerCase()
  if (status === 'available') return { color: 'green', label: t('服务中') }
  if (status === 'degraded') return { color: 'orange', label: t('服务异常') }
  if (status === 'unbound') return { color: 'gold', label: t('未绑定') }
  if (status === 'contract_drift') return { color: 'red', label: t('契约漂移') }
  if (status === 'inactive') return { color: 'default', label: t('未生效') }
  return { color: 'default', label: t('不可调用') }
}

function kindLabel(kind) {
  if (kind === 'action') return 'Action'
  if (kind === 'function') return 'Function'
  if (kind === 'data') return t('数据服务')
  return kind || t('能力')
}

function anchorLabel(service) {
  if (service?.kind === 'data') return t('本体级锚定')
  const anchors = service?.anchors || {}
  const semantic = anchors.semantic?.complete
  const implementation = anchors.implementation?.complete
  const evidence = anchors.evidence?.status === 'recorded'
  if (semantic && implementation && evidence) return t('完整')
  if (semantic && implementation) return t('语义/实现已锚定')
  if (semantic) return t('仅语义锚定')
  return t('待补充')
}

function implementationLabel(service) {
  const implementation = service?.implementation || {}
  if (implementation.mode === 'sandbox_code') return t('代码版本 #{0}', [implementation.function_version_id])
  if (implementation.mode === 'rest_read_only') return t('REST 只读语义包')
  if (implementation.mode === 'mcp_jsonrpc') return t('MCP JSON-RPC 接入')
  return [implementation.provider_key, implementation.method, implementation.path].filter(Boolean).join(' · ') || t('待配置')
}

function implementationSummary(service) {
  const implementation = service?.implementation || {}
  if (implementation.mode === 'sandbox_code') return t('平台代码')
  if (implementation.mode === 'rest_read_only') return t('只读语义包')
  if (implementation.mode === 'mcp_jsonrpc') return t('MCP 接入')
  if (implementation.provider_key || implementation.method || implementation.path) return t('外部服务')
  return t('待配置')
}

function entityLabel(service) {
  if (service?.kind === 'data') return t('本体级')
  return service?.entity_name || service?.entity_alias || service?.entity_key || t('未关联对象')
}

function semanticAnchorText(service) {
  const semantic = service?.anchors?.semantic || {}
  const version = semantic.ontology_version_id ? `#${semantic.ontology_version_id}` : '-'
  const entity = service?.kind === 'data' ? t('本体级') : (service?.entity_key || t('未绑定对象'))
  return t('版本 {0} · {1}', [version, entity])
}

function invocationLabel(invocation) {
  if (!invocation?.last_at) return t('尚未调用')
  return t('{0} · {1}', [invocation.last_success ? t('成功') : t('失败'), formatAppDateTime(invocation.last_at) || '-'])
}

function openDetail(service) {
  selectedService.value = service
  detailOpen.value = true
}

async function copyEndpoint(endpoint) {
  try {
    await navigator.clipboard.writeText(String(endpoint || ''))
    message.success(t('消费端点已复制'))
  } catch {
    message.error(t('无法复制消费端点'))
  }
}

watch(() => props.catalog, () => {
  if (!selectedService.value) return
  selectedService.value = services.value.find(item => item.service_id === selectedService.value.service_id) || null
  if (!selectedService.value) detailOpen.value = false
})
</script>

<template>
  <section class="service-catalog">
    <header class="service-catalog__header">
      <div>
        <strong><ApiOutlined />{{ $t('服务目录') }}</strong>
        <span>{{ $t('查看当前已发布本体能够向应用、AI 和业务系统提供的服务能力。') }}</span>
      </div>
      <div class="service-catalog__actions">
        <a-select
          v-if="navigationMode !== 'external'"
          :value="selectedVersionId"
          size="small"
          class="version-select"
          :disabled="!publishedVersions.length"
          :aria-label="$t('选择服务目录本体版本')"
          @change="emit('version-change', $event)"
        >
          <a-select-option v-for="item in publishedVersions" :key="item.id" :value="item.id">
            {{ item.version || $t('版本 \u007b0\u007d', [item.id]) }}
          </a-select-option>
        </a-select>
        <a-tooltip :title="$t('刷新服务目录')">
          <a-button size="small" :loading="loading" :aria-label="$t('刷新服务目录')" @click="emit('refresh')">
            <ReloadOutlined />
          </a-button>
        </a-tooltip>
        <a-button v-if="navigationMode === 'external'" type="link" size="small" @click="emit('open-run')"> {{ $t('去应用与消费绑定') }} </a-button>
      </div>
    </header>

    <div v-if="publishedVersions.length && !(summary.active_consumer_count || 0)" class="service-onboarding-strip">
      <strong>{{ $t('还没有应用在调用这些服务') }}</strong>
      <span>{{ $t('让外部应用接入需要三步：') }}</span>
      <ol>
        <li>{{ $t('在“应用与消费”中把应用（API Client）绑定到已发布版本；') }}</li>
        <li>{{ $t('为该绑定生成服务密钥，应用凭密钥调用；') }}</li>
        <li>{{ $t('或在“应用与消费 → 能力试运行”先自己验证一遍能力。') }}</li>
      </ol>
      <a-button type="link" size="small" @click="emit('open-run')">{{ $t('去绑定应用') }}</a-button>
    </div>

    <a-alert
      v-if="!publishedVersions.length"
      type="warning"
      show-icon
      :message="$t('本体尚未提供对外服务')"
      :description="$t('先在“版本与变更”中发布明确版本。草稿能力不会进入服务目录，也不会隐式使用未发布版本。')"
    />

    <a-alert
      v-else-if="error"
      type="error"
      show-icon
      :message="$t('服务目录读取失败')"
      :description="error"
    />

    <a-alert
      v-else-if="hasOnlyDataServices"
      type="info"
      show-icon
      :message="$t('当前版本没有 Action / Function，本体语义数据服务已经可用')"
      :description="$t('已发布本体即使不定义任何能力，也能通过“本体语义版本包”和“MCP 数据接入”对外提供对象、属性、关系与映射数据：接入地址见下方“数据服务接入”面板与页面底部的“服务与集成”。需要写操作或计算能力时，再到“结构治理 → Action / Function”中补充并重新固化版本。')"
    />

    <template v-else-if="catalog || loading">
      <div class="service-context-bar">
        <a-tag :color="statusMeta(catalog?.service_status).color"> {{ $t('服务状态：\u007b0\u007d', [statusMeta(catalog?.service_status).label]) }}
        </a-tag>
        <span>{{ $t('版本') }} <strong>{{ release.version || '-' }}</strong></span>
        <span>{{ $t('\u007b0\u007d/\u007b1\u007d 项可调用', [summary.callable_count || 0, summary.total_count || 0]) }}</span>
        <span>{{ $t('\u007b0\u007d 个激活的消费绑定', [summary.active_consumer_count || 0]) }}</span>
        <span>{{ $t('最近调用 \u007b0\u007d', [formatAppDateTime(summary.latest_invocation_at) || '-']) }}</span>
        <span>{{ $t('认证已配置') }}</span>
        <details class="service-context-details">
          <summary>{{ $t('查看技术信息') }}</summary>
          <code>{{ $t('ontology_version_id=\u007b0\u007d · 契约哈希 \u007b1\u007d', [release.ontology_version_id || selectedVersionId, String(release.content_hash || '-').slice(0, 12)]) }}</code>
        </details>
      </div>

      <div v-if="dataServiceRows.length" class="data-connect-panel">
        <header class="data-connect-panel__header">
          <div>
            <strong>{{ $t('数据服务接入') }}</strong>
            <span>{{ $t('不需要定义 Action / Function：应用凭服务密钥即可读取本体的对象、属性、关系与映射数据。') }}</span>
          </div>
          <a-button type="link" size="small" @click="emit('open-guide')">{{ $t('查看接入说明') }}</a-button>
        </header>
        <div class="data-connect-panel__grid">
          <article v-for="row in dataServiceRows" :key="row.key" class="data-connect-item">
            <div class="data-connect-item__heading">
              <strong>{{ row.name }}</strong>
              <a-tag color="blue">{{ row.scope }}</a-tag>
            </div>
            <span>{{ row.description }}</span>
            <div class="data-connect-item__endpoint">
              <code>{{ row.endpoint }}</code>
              <a-button type="text" size="small" :aria-label="$t('复制 \u007b0\u007d 地址', [row.name])" @click="copyEndpoint(row.endpoint)"><CopyOutlined /></a-button>
            </div>
          </article>
        </div>
        <footer class="data-connect-panel__footer"> {{ $t('认证方式：请求头携带') }} <code>X-API-Key-ID</code> / <code>X-API-Key-Secret</code>{{ $t('；调用方必须是已绑定该版本的应用（API Client），并固定使用版本号、不跟随工作稿。') }} </footer>
      </div>

      <div
        class="service-filters"
        :class="{ 'service-filters--external': navigationMode === 'external' }"
      >
        <a-input v-model:value="search" size="small" allow-clear :placeholder="$t('搜索服务能力、对象或技术标识')" />
        <a-segmented
          v-if="navigationMode !== 'external'"
          v-model:value="selectedKindFilter"
          size="small"
          :options="[
            { label: $t('全部'), value: 'all' },
            { label: $t('数据服务'), value: 'data' },
            { label: 'Action', value: 'action' },
            { label: 'Function', value: 'function' },
          ]"
        />
        <a-select v-if="navigationMode !== 'external'" v-model:value="selectedStateFilter" size="small" class="state-select">
          <a-select-option value="all">{{ $t('全部状态') }}</a-select-option>
          <a-select-option value="callable">{{ $t('可调用') }}</a-select-option>
          <a-select-option value="blocked">{{ $t('不可调用') }}</a-select-option>
        </a-select>
        <a-button size="small" @click="emit('open-run')">{{ $t('应用与消费') }}</a-button>
      </div>

      <a-table
        class="service-table"
        :data-source="filteredServices"
        :loading="loading"
        :pagination="servicePagination"
        row-key="service_id"
        size="small"
        :scroll="{ x: 1120 }"
      >
        <a-table-column key="service" :title="$t('服务能力')" :width="230">
          <template #default="{ record }">
            <button type="button" class="service-name" @click="openDetail(record)">
              <strong>{{ record.display_name }}</strong>
            </button>
          </template>
        </a-table-column>
        <a-table-column key="kind" :title="$t('类型')" :width="90">
          <template #default="{ record }">{{ kindLabel(record.kind) }}</template>
        </a-table-column>
        <a-table-column key="entity" :title="$t('所属对象')" :width="140"><template #default="{ record }">{{ entityLabel(record) }}</template></a-table-column>
        <a-table-column key="anchors" :title="$t('语义锚点')" :width="160">
          <template #default="{ record }">{{ anchorLabel(record) }}</template>
        </a-table-column>
        <a-table-column key="implementation" :title="$t('实现绑定')" :width="230">
          <template #default="{ record }"><span class="truncate" :title="implementationLabel(record)">{{ implementationSummary(record) }}</span></template>
        </a-table-column>
        <a-table-column key="state" :title="$t('状态')" :width="110">
          <template #default="{ record }"><a-tag :color="statusMeta(record.service_state).color">{{ statusMeta(record.service_state).label }}</a-tag></template>
        </a-table-column>
        <a-table-column data-index="consumer_count" key="consumers" :title="$t('消费方')" :width="85" />
        <a-table-column key="invocation" :title="$t('最近调用')" :width="170">
          <template #default="{ record }">{{ invocationLabel(record.recent_invocation) }}</template>
        </a-table-column>
        <a-table-column key="action" :title="$t('操作')" :width="80" fixed="right">
          <template #default="{ record }"><a-button type="link" size="small" @click="openDetail(record)">{{ $t('查看') }}</a-button></template>
        </a-table-column>
      </a-table>
      <a-empty v-if="!filteredServices.length && !loading" :image="false" :description="$t('当前筛选条件下没有服务能力')" />
    </template>

    <a-drawer v-model:open="detailOpen" :title="$t('服务能力详情')" width="min(720px, 92vw)">
      <div v-if="selectedService" class="service-detail">
        <header>
          <div><strong>{{ selectedService.display_name }}</strong><code>{{ selectedService.kind }}:{{ selectedService.key }}</code></div>
          <a-tag :color="statusMeta(selectedService.service_state).color">{{ statusMeta(selectedService.service_state).label }}</a-tag>
        </header>
        <a-alert
          v-if="selectedService.blockers?.length"
          type="warning"
          show-icon
          :message="$t('当前服务不可对外调用')"
          :description="selectedService.blockers.map(item => item.message).join('；')"
        />
        <section>
          <h3>{{ $t('服务锚点') }}</h3>
          <dl class="anchor-grid">
            <div><dt>{{ $t('语义锚点') }}</dt><dd><CheckCircleOutlined />{{ semanticAnchorText(selectedService) }}</dd></div>
            <div><dt>{{ $t('依据锚点') }}</dt><dd :class="{ warning: selectedService.anchors?.evidence?.status !== 'recorded' }"><ExclamationCircleOutlined />{{ selectedService.anchors?.evidence?.status === 'recorded' ? $t('\u007b0\u007d 项', [selectedService.anchors.evidence.count]) : $t('尚未记录') }}</dd></div>
            <div><dt>{{ $t('实现绑定') }}</dt><dd>{{ implementationLabel(selectedService) }}</dd></div>
            <div><dt>{{ $t('权限门禁') }}</dt><dd>{{ $t('\u007b0\u007d 项权限 · \u007b1\u007d', [selectedService.anchors?.governance?.permission_count || 0, selectedService.anchors?.governance?.requires_confirmation ? $t('需要确认') : $t('无需确认')]) }}</dd></div>
            <div><dt>{{ $t('验证状态') }}</dt><dd>{{ selectedService.anchors?.verification?.status || 'not_run' }}</dd></div>
            <div><dt>{{ $t('最近调用') }}</dt><dd>{{ invocationLabel(selectedService.recent_invocation) }}</dd></div>
            <div v-if="selectedService.scope"><dt>{{ $t('允许的服务范围') }}</dt><dd><code>{{ selectedService.scope }}</code></dd></div>
          </dl>
        </section>
        <section>
          <div class="detail-section-heading"><h3>{{ $t('消费端点') }}</h3><a-tooltip :title="$t('复制消费端点')"><a-button type="text" size="small" :aria-label="$t('复制消费端点')" @click="copyEndpoint(selectedService.endpoint)"><CopyOutlined /></a-button></a-tooltip></div>
          <code class="endpoint-code">{{ selectedService.endpoint }}</code>
          <p v-if="selectedService.kind === 'data'">{{ $t('数据服务是只读入口：调用方必须先在本项目创建 API Client 并绑定到该版本，再用请求头') }} <code>X-API-Key-ID</code> / <code>X-API-Key-Secret</code> {{ $t('携带具备相应 Scope 的密钥访问。语义版本包永远返回固化时的快照，不随工作稿变化；完整示例见“帮助 → 使用说明 → 如何接入”。') }}</p>
          <p v-else>{{ $t('目录读取使用 ontology.services.read，能力调用使用 ontology.services.invoke；确认执行 Action 还需要 ontology.services.action.confirm。API Client 必须绑定当前项目，其 tenant_id 对应激活的 consumer_key。Action 幂等键会转发给业务 Provider，平台负责审计但不替 Provider 承诺去重。') }}</p>
        </section>
        <section>
          <h3>{{ $t('公开服务契约') }}</h3>
          <pre>{{ JSON.stringify(selectedService.contract || {}, null, 2) }}</pre>
        </section>
      </div>
    </a-drawer>
  </section>
</template>

<style scoped>
.service-catalog { min-width: 0; padding: 12px 0 2px; color: #344054; font-size: 14px; }
.service-catalog__header { display: flex; min-height: 40px; align-items: center; justify-content: space-between; gap: 14px; margin-bottom: 10px; }
.service-catalog__header > div:first-child { display: grid; gap: 2px; min-width: 0; }
.service-catalog__header strong { display: inline-flex; align-items: center; gap: 6px; color: #22304b; font-size: 14px; }
.service-catalog__header span { color: #718096; font-size: 11px; }
.service-catalog__actions { display: inline-flex; align-items: center; gap: 6px; }
.version-select { width: 170px; }
.service-context-bar { display: flex; min-height: 38px; align-items: center; flex-wrap: wrap; gap: 7px 13px; margin-bottom: 10px; padding: 6px 9px; border: 1px solid #dbe5f4; background: #f8fbff; color: #64748b; font-size: 11px; }
.service-context-bar strong { color: #344054; }.service-context-bar code { color: #475467; font-size: 10px; }
.service-context-details { display: inline-flex; align-items: center; gap: 5px; }
.service-context-details summary { color: #466ac0; cursor: pointer; font-size: 12px; }
.service-context-details code { margin-left: 4px; font-size: 12px; }
.data-connect-panel { display: grid; gap: 8px; margin-bottom: 10px; padding: 11px 12px; border: 1px solid #cfe3ff; border-radius: 7px; background: #f4f9ff; }
.data-connect-panel__header { display: flex; align-items: flex-start; justify-content: space-between; gap: 12px; }
.data-connect-panel__header > div { display: grid; gap: 2px; min-width: 0; }
.data-connect-panel__header strong { color: #1d3c78; font-size: 13px; }
.data-connect-panel__header span { color: #526176; font-size: 11px; line-height: 1.6; }
.data-connect-panel__grid { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 8px; }
.data-connect-item { display: grid; gap: 5px; min-width: 0; padding: 9px 10px; border: 1px solid #dbe7f8; border-radius: 6px; background: #fff; }
.data-connect-item__heading { display: flex; align-items: center; justify-content: space-between; gap: 8px; }
.data-connect-item__heading strong { color: #22304b; font-size: 12px; }
.data-connect-item > span { color: #667085; font-size: 11px; line-height: 1.55; }
.data-connect-item__endpoint { display: flex; align-items: center; justify-content: space-between; gap: 6px; min-width: 0; padding: 5px 7px; border-radius: 4px; background: #f4f6f8; }
.data-connect-item__endpoint code { overflow: hidden; color: #475467; font-size: 10px; text-overflow: ellipsis; white-space: nowrap; }
.data-connect-panel__footer { color: #667085; font-size: 11px; line-height: 1.6; }
.data-connect-panel__footer code { color: #245dc7; font-size: 10px; }
@media (max-width: 980px) { .data-connect-panel__grid { grid-template-columns: 1fr; } }
.service-onboarding-strip { display: grid; gap: 4px; margin-bottom: 10px; padding: 11px 12px; border: 1px solid #dbe5f4; border-radius: 6px; background: #f8fbff; }
.service-onboarding-strip strong { color: #22304b; font-size: 13px; }
.service-onboarding-strip span, .service-onboarding-strip li { color: #667085; font-size: 12px; line-height: 1.6; }
.service-onboarding-strip ol { margin: 2px 0 0; padding-left: 18px; }
.service-onboarding-strip .ant-btn { justify-self: start; padding-left: 0; }
.service-filters { display: grid; grid-template-columns: minmax(240px, 1fr) auto 130px auto; align-items: center; gap: 8px; margin-bottom: 10px; }
.service-filters--external { grid-template-columns: minmax(240px, 1fr) auto; }
.state-select { width: 130px; }.service-table { border: 1px solid #e7ebf1; }.service-name { display: grid; gap: 2px; width: 100%; padding: 0; border: 0; background: transparent; cursor: pointer; text-align: left; }.service-name strong { overflow: hidden; color: #245dc7; font-size: 12px; text-overflow: ellipsis; white-space: nowrap; }.service-name code { color: #7a8495; font-size: 10px; }.truncate { display: block; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }.service-detail { display: grid; gap: 18px; }.service-detail > header { display: flex; align-items: flex-start; justify-content: space-between; gap: 12px; }.service-detail > header > div { display: grid; gap: 3px; }.service-detail > header strong { color: #22304b; font-size: 17px; }.service-detail > header code { color: #64748b; font-size: 11px; }.service-detail section { display: grid; gap: 8px; }.service-detail h3 { margin: 0; color: #344054; font-size: 13px; }.anchor-grid { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 8px; margin: 0; }.anchor-grid div { min-width: 0; padding: 8px 9px; border: 1px solid #e7ebf1; background: #fafbfd; }.anchor-grid dt { color: #7a8495; font-size: 10px; }.anchor-grid dd { display: flex; align-items: center; gap: 5px; margin: 3px 0 0; color: #344054; font-size: 11px; }.anchor-grid dd.warning { color: #b54708; }.detail-section-heading { display: flex; align-items: center; justify-content: space-between; }.endpoint-code { display: block; overflow-x: auto; padding: 9px; background: #f4f6f8; color: #344054; font-size: 11px; white-space: nowrap; }.service-detail p { margin: 0; color: #667085; font-size: 11px; line-height: 1.6; }.service-detail pre { max-height: 360px; margin: 0; overflow: auto; padding: 10px; background: #101828; color: #d0d5dd; font-size: 11px; line-height: 1.5; white-space: pre-wrap; word-break: break-word; }
@media (max-width: 760px) { .service-catalog__header { align-items: flex-start; flex-direction: column; }.service-catalog__actions { width: 100%; }.version-select { flex: 1; width: auto; }.service-filters { grid-template-columns: 1fr 1fr; }.service-filters > :first-child { grid-column: 1 / -1; }.anchor-grid { grid-template-columns: 1fr; } }
.service-catalog .service-context-bar,
.service-catalog .service-catalog__header span,
.service-catalog .service-name code,
.service-catalog .truncate { font-size: 13px; }
.service-catalog .service-name strong { font-size: 14px; }
</style>

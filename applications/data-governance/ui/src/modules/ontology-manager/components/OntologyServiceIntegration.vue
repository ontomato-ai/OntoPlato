<script setup>
import { computed, ref, watch } from 'vue'
import { ApiOutlined, CopyOutlined, PlusOutlined, ReloadOutlined, SendOutlined } from '@ant-design/icons-vue'
import { Modal, message } from 'ant-design-vue'
import api from '@/api'
import { formatAppDateTime } from '@/utils/time.js'
import { t } from '@/i18n'

const props = defineProps({
  projectId: { type: [Number, String], required: true },
  ontologyId: { type: [Number, String], required: true },
  versions: { type: Array, default: () => [] },
  selectedVersionId: { type: [Number, String], default: null },
})

const loading = ref(false)
const saving = ref(false)
const rows = ref([])
const dialogOpen = ref(false)
const form = ref({ name: '', destination_url: '', webhook_secret: '' })

const publishedVersions = computed(() => props.versions.filter(item => (
  String(item.release_kind || '').toLowerCase() === 'published'
  || (!item.release_kind && String(item.status || '').toLowerCase() === 'published')
)))
const selectedVersion = computed(() => publishedVersions.value.find(item => String(item.id) === String(props.selectedVersionId)) || publishedVersions.value[0] || null)
const versionId = computed(() => selectedVersion.value?.id || null)
const restCatalogUrl = computed(() => `/api/v1/ontology/${props.ontologyId}/services/versions/${versionId.value || '{version_id}'}/catalog?project_id=${props.projectId}`)
const packageUrl = computed(() => `/api/v1/ontology/${props.ontologyId}/services/versions/${versionId.value || '{version_id}'}/package?project_id=${props.projectId}`)
const mcpUrl = computed(() => `/api/v1/ontology/${props.ontologyId}/services/versions/${versionId.value || '{version_id}'}/mcp?project_id=${props.projectId}&environment_key=default`)

const restCatalogExample = computed(() => [
  `curl -X GET "${restCatalogUrl.value}" \\`,
  t('  -H "X-API-Key-ID: <密钥ID>" \\'),
  t('  -H "X-API-Key-Secret: <密钥Secret>"'),
].join('\n'))
const packageExample = computed(() => [
  `curl -X GET "${packageUrl.value}" \\`,
  t('  -H "X-API-Key-ID: <密钥ID>" \\'),
  t('  -H "X-API-Key-Secret: <密钥Secret>"'),
].join('\n'))
const mcpInitializeExample = computed(() => [
  `curl -X POST "${mcpUrl.value}" \\`,
  '  -H "Content-Type: application/json" \\',
  t('  -H "X-API-Key-ID: <密钥ID>" \\'),
  t('  -H "X-API-Key-Secret: <密钥Secret>" \\'),
  '  -d \'{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2025-06-18","capabilities":{},"clientInfo":{"name":"my-app","version":"1.0"}}}\'',
].join('\n'))
const mcpResourcesExample = computed(() => [
  `curl -X POST "${mcpUrl.value}" \\`,
  '  -H "Content-Type: application/json" \\',
  t('  -H "X-API-Key-ID: <密钥ID>" \\'),
  t('  -H "X-API-Key-Secret: <密钥Secret>" \\'),
  '  -d \'{"jsonrpc":"2.0","id":2,"method":"resources/list"}\'',
].join('\n'))

function unwrap(value) {
  let next = value
  for (let i = 0; i < 2; i += 1) {
    if (!next || typeof next !== 'object' || Array.isArray(next) || !Object.prototype.hasOwnProperty.call(next, 'data')) break
    next = next.data
  }
  return next
}

function openCreate() {
  if (!versionId.value) {
    message.warning(t('请先选择已发布版本'))
    return
  }
  form.value = { name: '', destination_url: '', webhook_secret: '' }
  dialogOpen.value = true
}

async function load() {
  if (!props.projectId || !props.ontologyId) return
  loading.value = true
  try {
    const response = await api.ontology.listManagerDistributions(Number(props.projectId), Number(props.ontologyId))
    const value = unwrap(response)
    rows.value = Array.isArray(value) ? value : value?.items || value?.subscriptions || []
  } catch (error) {
    rows.value = []
    message.error(error?.response?.data?.detail || error?.message || t('语义包分发信息读取失败'))
  } finally {
    loading.value = false
  }
}

async function createDistribution() {
  if (!versionId.value || !form.value.name.trim() || !form.value.destination_url.trim()) {
    message.error(t('请填写订阅名称、目标地址和已发布版本'))
    return
  }
  saving.value = true
  try {
    await api.ontology.createManagerDistribution(Number(props.projectId), Number(props.ontologyId), {
      ontology_version_id: Number(versionId.value),
      name: form.value.name.trim(),
      destination_url: form.value.destination_url.trim(),
      webhook_secret: form.value.webhook_secret || null,
    })
    dialogOpen.value = false
    message.success(t('语义包分发订阅已创建'))
    await load()
  } catch (error) {
    message.error(error?.response?.data?.detail || error?.message || t('分发订阅创建失败'))
  } finally {
    saving.value = false
  }
}

function copy(value) {
  if (!value) return
  const write = navigator.clipboard?.writeText?.(value)
  if (!write) {
    message.warning(t('复制失败，请手动选择'))
    return
  }
  write.then(() => message.success(t('地址已复制'))).catch(() => message.warning(t('复制失败，请手动选择')))
}

function preview(row) {
  Modal.confirm({
    title: t('预览语义包分发'),
    content: t('将读取固定版本 {0} 的本体包，不会向目标地址发送数据。', [row.ontology_version_id]),
    okText: t('预览'),
    cancelText: t('取消'),
    async onOk() {
      try {
        await api.ontology.deliverManagerDistribution(Number(props.projectId), Number(props.ontologyId), row.id, true)
        message.success(t('分发预览完成'))
      } catch (error) {
        message.error(error?.response?.data?.detail || error?.message || t('分发预览失败'))
        throw error
      }
    },
  })
}

function deliverDistribution(row) {
  Modal.confirm({
    title: t('投递语义包'),
    content: t('将把固定版本 {0} 的语义包发送到 {1}。', [row.ontology_version_id, row.destination_url]),
    okText: t('确认投递'),
    cancelText: t('取消'),
    async onOk() {
      try {
        await api.ontology.deliverManagerDistribution(Number(props.projectId), Number(props.ontologyId), row.id, false)
        message.success(t('语义包已投递'))
        await load()
      } catch (error) {
        message.error(error?.response?.data?.detail || error?.message || t('语义包投递失败'))
        throw error
      }
    },
  })
}

watch(() => [props.projectId, props.ontologyId], load, { immediate: true })
</script>

<template>
  <section class="service-integration">
    <header class="integration-header">
      <div><strong><ApiOutlined /> {{ $t('服务与集成') }}</strong><span>{{ $t('所有入口都固定绑定已发布本体版本，凭据由服务端管理。') }}</span></div>
      <a-button size="small" :loading="loading" :aria-label="$t('刷新服务与集成')" @click="load"><ReloadOutlined />{{ $t('刷新') }}</a-button>
    </header>

    <div class="integration-auth-hint">
      <strong>{{ $t('接入前置条件') }}</strong>
      <span>{{ $t('① 调用方已在“系统管理 → 平台管理”注册为 API Client；② 在“应用与消费 → 应用绑定”中绑定到本版本；③ 为该绑定生成服务密钥（勾选所需 Scope）。所有请求都通过') }} <code>X-API-Key-ID</code> / <code>X-API-Key-Secret</code> {{ $t('请求头认证，并固定使用版本号、不跟随工作稿。') }}</span>
    </div>

    <div class="endpoint-grid">
      <article>
        <div><strong>{{ $t('REST 服务目录') }}</strong><small>{{ $t('读取能力、版本和调用约束') }}</small></div>
        <code>{{ restCatalogUrl }}</code>
        <a-button type="text" size="small" :aria-label="$t('复制 REST 服务目录地址')" @click="copy(restCatalogUrl)"><CopyOutlined /></a-button>
        <details class="endpoint-example">
          <summary>{{ $t('请求示例（Scope：ontology.services.read）') }}</summary>
          <div class="endpoint-example__body">
            <pre>{{ restCatalogExample }}</pre>
            <a-button type="text" size="small" :aria-label="$t('复制 REST 服务目录示例')" @click="copy(restCatalogExample)"><CopyOutlined /></a-button>
          </div>
        </details>
      </article>
      <article>
        <div><strong>{{ $t('本体语义版本包') }}</strong><small>{{ $t('对象、属性、关系与映射契约（只读快照）') }}</small></div>
        <code>{{ packageUrl }}</code>
        <a-button type="text" size="small" :aria-label="$t('复制本体版本包地址')" @click="copy(packageUrl)"><CopyOutlined /></a-button>
        <details class="endpoint-example">
          <summary>{{ $t('请求示例（Scope：ontology.registry.read）') }}</summary>
          <div class="endpoint-example__body">
            <pre>{{ packageExample }}</pre>
            <a-button type="text" size="small" :aria-label="$t('复制本体版本包示例')" @click="copy(packageExample)"><CopyOutlined /></a-button>
          </div>
        </details>
      </article>
      <article>
        <div><strong>{{ $t('MCP 服务') }}</strong><small>{{ $t('Resources 与已发布 Tools（JSON-RPC 2.0）') }}</small></div>
        <code>{{ mcpUrl }}</code>
        <a-button type="text" size="small" :aria-label="$t('复制 MCP 地址')" @click="copy(mcpUrl)"><CopyOutlined /></a-button>
        <details class="endpoint-example">
          <summary>{{ $t('请求示例（initialize / resources/list）') }}</summary>
          <div class="endpoint-example__body">
            <pre>{{ mcpInitializeExample }}</pre>
            <a-button type="text" size="small" :aria-label="$t('复制 MCP initialize 示例')" @click="copy(mcpInitializeExample)"><CopyOutlined /></a-button>
            <pre>{{ mcpResourcesExample }}</pre>
            <a-button type="text" size="small" :aria-label="$t('复制 MCP resources 示例')" @click="copy(mcpResourcesExample)"><CopyOutlined /></a-button>
          </div>
        </details>
      </article>
    </div>

    <div class="integration-toolbar"><div><strong>{{ $t('语义包分发') }}</strong><span>{{ $t('将指定版本投递到已允许的外部平台，目标地址必须是 HTTPS。') }}</span></div><a-button type="primary" size="small" :disabled="!versionId" @click="openCreate"><PlusOutlined />{{ $t('新建订阅') }}</a-button></div>
    <a-table :data-source="rows" :loading="loading" row-key="id" size="small" :pagination="{ pageSize: 6, hideOnSinglePage: true }" :scroll="{ x: 860 }">
      <a-table-column :title="$t('订阅')" data-index="name" :width="180" />
      <a-table-column :title="$t('版本')" data-index="ontology_version_id" :width="90" />
      <a-table-column :title="$t('目标地址')" data-index="destination_url" :width="300" />
      <a-table-column :title="$t('状态')" data-index="status" :width="90" />
      <a-table-column :title="$t('最近投递')" :width="150"><template #default="{ record }">{{ record.last_delivered_at ? formatAppDateTime(record.last_delivered_at) : $t('尚未投递') }}</template></a-table-column>
      <a-table-column :title="$t('操作')" :width="180" fixed="right"><template #default="{ record }"><a-button type="link" size="small" @click="preview(record)">{{ $t('预览') }}</a-button><a-button type="link" size="small" :disabled="record.status !== 'active'" @click="deliverDistribution(record)"><SendOutlined />{{ $t('投递') }}</a-button></template></a-table-column>
    </a-table>
    <a-empty v-if="!rows.length && !loading" :image="false" :description="$t('尚未配置语义包分发订阅')" />

    <a-modal v-model:open="dialogOpen" :title="$t('新建语义包分发订阅')" :confirm-loading="saving" :ok-text="$t('保存订阅')" :cancel-text="$t('取消')" @ok="createDistribution">
      <a-form layout="vertical">
        <a-form-item :label="$t('订阅名称')" required><a-input v-model:value="form.name" :placeholder="$t('例如 CRM 语义服务')" /></a-form-item>
        <a-form-item :label="$t('目标 HTTPS 地址')" required><a-input v-model:value="form.destination_url" placeholder="https://consumer.example/ontology" /></a-form-item>
        <a-form-item :label="$t('Webhook 签名密钥')"><a-input-password v-model:value="form.webhook_secret" :placeholder="$t('可选，保存后不可读取')" /></a-form-item>
        <a-alert type="info" show-icon :message="$t('固定版本')" :description="$t('本次订阅将绑定已发布版本 \u007b0\u007d，不会跟随 latest。', [versionId || '-'])" />
      </a-form>
    </a-modal>
  </section>
</template>

<style scoped>
.service-integration { display: grid; gap: 12px; padding: 12px 0 4px; color: #344054; font-size: 14px; }
.integration-header, .integration-toolbar { display: flex; align-items: center; justify-content: space-between; gap: 12px; }
.integration-header > div, .integration-toolbar > div { display: grid; gap: 3px; min-width: 0; }
.integration-header strong, .integration-toolbar strong { display: inline-flex; align-items: center; gap: 6px; color: #22304b; }
.integration-header span, .integration-toolbar span { color: #718096; font-size: 12px; }
.integration-auth-hint { display: grid; gap: 3px; padding: 10px 12px; border: 1px solid #d5e4f7; border-radius: 7px; background: #f6faff; }
.integration-auth-hint strong { color: #22304b; font-size: 12px; }
.integration-auth-hint span { color: #526176; font-size: 11px; line-height: 1.7; }
.integration-auth-hint code { color: #245dc7; font-size: 10px; }
.endpoint-grid { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 8px; align-items: start; }
.endpoint-grid article { display: grid; grid-template-columns: minmax(0, 1fr) auto; gap: 7px; align-items: center; padding: 9px 10px; border: 1px solid #e7ebf1; background: #fff; }
.endpoint-grid article > div:first-child { display: grid; gap: 2px; min-width: 0; grid-column: 1 / -1; }
.endpoint-grid strong { color: #344054; font-size: 13px; }.endpoint-grid small { color: #7a8495; font-size: 11px; }.endpoint-grid code { overflow: hidden; color: #475467; font-size: 10px; text-overflow: ellipsis; white-space: nowrap; }
.endpoint-example { grid-column: 1 / -1; border-top: 1px dashed #e7ebf1; padding-top: 6px; }
.endpoint-example summary { color: #245dc7; cursor: pointer; font-size: 11px; }
.endpoint-example__body { display: grid; gap: 5px; margin-top: 6px; }
.endpoint-example pre { margin: 0; padding: 8px 9px; overflow-x: auto; background: #101828; color: #d0d5dd; font-size: 10px; line-height: 1.55; white-space: pre; }
.endpoint-example .ant-btn { justify-self: start; padding-left: 0; font-size: 11px; }
.integration-toolbar { padding-top: 5px; border-top: 1px solid #edf0f4; }.service-integration :deep(.ant-table) { border: 1px solid #e7ebf1; }
@media (max-width: 900px) { .endpoint-grid { grid-template-columns: 1fr; } .integration-header, .integration-toolbar { align-items: flex-start; flex-direction: column; } }
</style>

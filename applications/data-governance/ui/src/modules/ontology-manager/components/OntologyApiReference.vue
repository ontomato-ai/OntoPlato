<script setup>
import { computed, ref } from 'vue'
import {
  ApiOutlined,
  CopyOutlined,
  DownloadOutlined,
  KeyOutlined,
} from '@ant-design/icons-vue'
import { message } from 'ant-design-vue'
import {
  ONTOLOGY_API_CONVENTIONS,
  ONTOLOGY_API_ENDPOINTS,
  ONTOLOGY_API_ERRORS,
  ONTOLOGY_API_MCP_ERRORS,
  ONTOLOGY_API_MCP_METHODS,
  ONTOLOGY_API_REFERENCE_TITLE,
  ONTOLOGY_API_REFERENCE_VERSION,
} from '../docs/ontologyApiReference.js'
import { t } from '@/i18n'

const props = defineProps({
  projectId: { type: [Number, String], default: null },
  ontologyId: { type: [Number, String], default: null },
  versionId: { type: [Number, String], default: null },
})

const activeKey = ref('conventions')

const toc = computed(() => [
  { key: 'conventions', label: t('接入约定与认证') },
  ...ONTOLOGY_API_ENDPOINTS.map(item => ({ key: item.id, label: `${item.method} ${item.path.split('/').filter(Boolean).slice(-2).join('/')}` })),
  { key: 'mcp-methods', label: t('MCP 方法参考') },
  { key: 'errors', label: t('错误码') },
])

const hasConcrete = computed(() => Boolean(props.ontologyId && props.versionId))
const concreteBase = computed(() => `/api/v1/ontology/${props.ontologyId}/services/versions/${props.versionId}`)
const concreteUrls = computed(() => hasConcrete.value ? [
  {
    name: 'REST 服务目录',
    scope: 'ontology.services.read',
    url: `${concreteBase.value}/catalog?project_id=${props.projectId}`,
  },
  {
    name: '本体语义版本包',
    scope: 'ontology.registry.read',
    url: `${concreteBase.value}/package?project_id=${props.projectId}`,
  },
  {
    name: 'MCP 数据接入',
    scope: 'ontology.services.read / invoke',
    url: `${concreteBase.value}/mcp?project_id=${props.projectId}&environment_key=default`,
  },
] : [])

function methodTone(method) {
  if (method === 'GET') return 'green'
  if (method === 'POST') return 'blue'
  return 'default'
}

function jumpTo(key) {
  const target = document.getElementById(`api-${key}`)
  if (!target) return
  activeKey.value = key
  target.scrollIntoView({ behavior: 'smooth', block: 'start' })
}

async function copyText(text) {
  try {
    await navigator.clipboard.writeText(String(text || ''))
    message.success(t('已复制'))
  } catch {
    message.warning(t('复制失败，请手动选择'))
  }
}

function buildMarkdown() {
  const lines = []
  lines.push(`# ${ONTOLOGY_API_REFERENCE_TITLE}（${ONTOLOGY_API_REFERENCE_VERSION}）`)
  lines.push('')
  lines.push(t('> 本文档描述平台对外提供的本体服务接口。所有接口按“固化版本 + API Key”调用，'))
  lines.push(t('> 不提供 latest 隐式版本；密钥与绑定在平台“本体管理器 → 应用与消费”中管理。'))
  lines.push('')
  lines.push(t('## 1. 接入约定与认证'))
  lines.push('')
  lines.push(`- Base URL：\`${ONTOLOGY_API_CONVENTIONS.baseUrl}\``)
  for (const row of ONTOLOGY_API_CONVENTIONS.authRows) {
    lines.push(`- ${row.item}：${row.detail}`)
  }
  lines.push('')
  lines.push(t('### 1.1 Scope 权限'))
  lines.push('')
  lines.push(t('| Scope | 用途 |'))
  lines.push('| --- | --- |')
  for (const row of ONTOLOGY_API_CONVENTIONS.scopeRows) {
    lines.push(`| \`${row.scope}\` | ${row.usage} |`)
  }
  lines.push('')
  lines.push(t('### 1.2 响应信封'))
  lines.push('')
  lines.push(t('成功响应：'))
  lines.push('```json')
  lines.push(ONTOLOGY_API_CONVENTIONS.successEnvelope)
  lines.push('```')
  lines.push('')
  lines.push(t('错误响应：'))
  lines.push('```json')
  lines.push(ONTOLOGY_API_CONVENTIONS.errorEnvelope)
  lines.push('```')
  lines.push('')
  ONTOLOGY_API_ENDPOINTS.forEach((endpoint, index) => {
    lines.push(`## ${index + 2}. ${endpoint.method} ${endpoint.path}`)
    lines.push('')
    lines.push(t('- 说明：{0}', [endpoint.summary]))
    lines.push(t('- 认证：API Key，需要 Scope `{0}`', [endpoint.scope]))
    lines.push('')
    lines.push(t('### 请求参数（Query）'))
    lines.push('')
    lines.push(t('| 参数 | 必填 | 说明 |'))
    lines.push('| --- | --- | --- |')
    for (const item of endpoint.query) {
      lines.push(t('| `{0}` | {1} | {2} |', [item.name, item.required ? t('是') : t('否'), item.description]))
    }
    lines.push('')
    lines.push(t('### 请求头'))
    lines.push('')
    lines.push(t('| 请求头 | 必填 | 说明 |'))
    lines.push('| --- | --- | --- |')
    for (const item of endpoint.headers) {
      lines.push(t('| `{0}` | {1} | {2} |', [item.name, item.required ? t('是') : t('否'), item.description]))
    }
    if (endpoint.body?.length) {
      lines.push('')
      lines.push(t('### 请求体（JSON）'))
      lines.push('')
      lines.push(t('| 字段 | 类型 | 必填 | 说明 |'))
      lines.push('| --- | --- | --- | --- |')
      for (const item of endpoint.body) {
        lines.push(t('| `{0}` | {1} | {2} | {3} |', [item.name, item.type, item.required ? t('是') : t('否'), item.description]))
      }
    }
    lines.push('')
    lines.push(t('### 响应字段'))
    lines.push('')
    lines.push(t('| 字段 | 类型 | 说明 |'))
    lines.push('| --- | --- | --- |')
    for (const item of endpoint.response) {
      lines.push(`| \`${item.name}\` | ${item.type} | ${item.description} |`)
    }
    lines.push('')
    lines.push(t('### 调用示例'))
    lines.push('')
    lines.push('```bash')
    lines.push(endpoint.example)
    lines.push('```')
    if (endpoint.notes?.length) {
      lines.push('')
      for (const note of endpoint.notes) {
        lines.push(t('- 注意：{0}', [note]))
      }
    }
    lines.push('')
  })
  lines.push(t('## {0}. MCP 方法参考', [ONTOLOGY_API_ENDPOINTS.length + 2]))
  lines.push('')
  for (const item of ONTOLOGY_API_MCP_METHODS) {
    lines.push(`### ${item.method}`)
    lines.push('')
    lines.push(item.summary)
    lines.push('')
    lines.push(t('请求：'))
    lines.push('```json')
    lines.push(item.request)
    lines.push('```')
    lines.push('')
    lines.push(t('响应：'))
    lines.push('```json')
    lines.push(item.response)
    lines.push('```')
    lines.push('')
  }
  lines.push(t('## {0}. 错误码', [ONTOLOGY_API_ENDPOINTS.length + 3]))
  lines.push('')
  lines.push(t('### HTTP 错误'))
  lines.push('')
  lines.push(t('| 状态码 | 场景 | 消息示例 |'))
  lines.push('| --- | --- | --- |')
  for (const item of ONTOLOGY_API_ERRORS) {
    lines.push(`| ${item.status} | ${item.scenario} | ${item.message} |`)
  }
  lines.push('')
  lines.push(t('### MCP JSON-RPC 错误'))
  lines.push('')
  lines.push(t('| 错误码 | 场景 | 消息示例 |'))
  lines.push('| --- | --- | --- |')
  for (const item of ONTOLOGY_API_MCP_ERRORS) {
    lines.push(`| ${item.code} | ${item.scenario} | ${item.message} |`)
  }
  lines.push('')
  return lines.join('\n')
}

function downloadMarkdown() {
  const content = buildMarkdown()
  const blob = new Blob([content], { type: 'text/markdown;charset=utf-8' })
  const url = URL.createObjectURL(blob)
  const anchor = document.createElement('a')
  anchor.href = url
  anchor.download = 'ontology-service-api.md'
  document.body.appendChild(anchor)
  anchor.click()
  document.body.removeChild(anchor)
  URL.revokeObjectURL(url)
  message.success(t('接口文档已下载（ontology-service-api.md）'))
}
</script>

<template>
  <section class="api-reference">
    <header class="api-reference__header">
      <div>
        <span class="api-reference__kicker"><ApiOutlined /> {{ $t('第三方对接参考') }}</span>
        <h2>{{ ONTOLOGY_API_REFERENCE_TITLE }} <a-tag color="blue">{{ ONTOLOGY_API_REFERENCE_VERSION }}</a-tag></h2>
        <p>{{ $t('所有接口按“固化版本 + API Key”调用；Base URL 为') }} <code>{{ ONTOLOGY_API_CONVENTIONS.baseUrl }}</code>{{ $t('。机器可读的完整 OpenAPI 规格见平台') }} <code>/docs</code>。</p>
      </div>
      <a-button size="small" @click="downloadMarkdown"><DownloadOutlined />{{ $t('下载 Markdown 接口文档') }}</a-button>
    </header>

    <div v-if="hasConcrete" class="api-reference__concrete">
      <header>
        <div><strong>{{ $t('当前项目实际地址') }}</strong><span>{{ $t('本体 #\u007b0\u007d · 版本 #\u007b1\u007d（以下地址可直接复制）', [ontologyId, versionId]) }}</span></div>
      </header>
      <div class="api-reference__concrete-grid">
        <article v-for="item in concreteUrls" :key="item.name">
          <div class="concrete-heading"><strong>{{ item.name }}</strong><a-tag color="blue">{{ item.scope }}</a-tag></div>
          <div class="concrete-endpoint"><code>{{ item.url }}</code><a-button type="text" size="small" :aria-label="$t('复制 \u007b0\u007d 地址', [item.name])" @click="copyText(item.url)"><CopyOutlined /></a-button></div>
        </article>
      </div>
    </div>

    <div class="api-reference__layout">
      <nav class="api-reference__toc" :aria-label="$t('接口文档目录')">
        <span class="api-reference__toc-label">{{ $t('目录') }}</span>
        <button
          v-for="item in toc"
          :key="item.key"
          type="button"
          class="api-reference__toc-item"
          :class="{ 'api-reference__toc-item--active': activeKey === item.key }"
          @click="jumpTo(item.key)"
        >
          {{ item.label }}
        </button>
      </nav>

      <div class="api-reference__content">
        <section id="api-conventions" class="api-reference__section">
          <header class="api-section-heading"><h3>{{ $t('接入约定与认证') }}</h3><p>{{ $t('第三方接入前先完成：注册 API Client → 绑定固化版本 → 生成服务密钥。') }}</p></header>
          <div class="api-block">
            <h4><KeyOutlined /> {{ $t('认证方式') }}</h4>
            <table class="api-table">
              <thead><tr><th>{{ $t('要素') }}</th><th>{{ $t('说明') }}</th></tr></thead>
              <tbody>
                <tr v-for="row in ONTOLOGY_API_CONVENTIONS.authRows" :key="row.item">
                  <td>{{ row.item }}</td><td>{{ row.detail }}</td>
                </tr>
              </tbody>
            </table>
          </div>
          <div class="api-block">
            <h4>{{ $t('Scope 权限') }}</h4>
            <table class="api-table">
              <thead><tr><th>Scope</th><th>{{ $t('用途') }}</th></tr></thead>
              <tbody>
                <tr v-for="row in ONTOLOGY_API_CONVENTIONS.scopeRows" :key="row.scope">
                  <td><code>{{ row.scope }}</code></td><td>{{ row.usage }}</td>
                </tr>
              </tbody>
            </table>
          </div>
          <div class="api-block api-block--grid">
            <div>
              <h4>{{ $t('成功响应信封') }}</h4>
              <pre>{{ ONTOLOGY_API_CONVENTIONS.successEnvelope }}</pre>
              <a-button type="text" size="small" @click="copyText(ONTOLOGY_API_CONVENTIONS.successEnvelope)"><CopyOutlined />{{ $t('复制') }}</a-button>
            </div>
            <div>
              <h4>{{ $t('错误响应信封') }}</h4>
              <pre>{{ ONTOLOGY_API_CONVENTIONS.errorEnvelope }}</pre>
              <a-button type="text" size="small" @click="copyText(ONTOLOGY_API_CONVENTIONS.errorEnvelope)"><CopyOutlined />{{ $t('复制') }}</a-button>
            </div>
          </div>
        </section>

        <section
          v-for="endpoint in ONTOLOGY_API_ENDPOINTS"
          :id="`api-${endpoint.id}`"
          :key="endpoint.id"
          class="api-reference__section"
        >
          <header class="api-section-heading">
            <div class="api-endpoint-title">
              <a-tag :color="methodTone(endpoint.method)">{{ endpoint.method }}</a-tag>
              <h3>{{ endpoint.path }}</h3>
              <a-tag>{{ endpoint.scope }}</a-tag>
            </div>
            <p>{{ endpoint.summary }}</p>
          </header>
          <div class="api-path-row">
            <code>{{ endpoint.path }}</code>
            <a-button type="text" size="small" :aria-label="$t('复制接口路径')" @click="copyText(endpoint.path)"><CopyOutlined /></a-button>
          </div>
          <div class="api-block">
            <h4>{{ $t('请求参数（Query）') }}</h4>
            <table class="api-table">
              <thead><tr><th>{{ $t('参数') }}</th><th>{{ $t('必填') }}</th><th>{{ $t('说明') }}</th></tr></thead>
              <tbody>
                <tr v-for="item in endpoint.query" :key="item.name">
                  <td><code>{{ item.name }}</code></td>
                  <td>{{ item.required ? $t('是') : $t('否') }}</td>
                  <td>{{ item.description }}</td>
                </tr>
              </tbody>
            </table>
          </div>
          <div class="api-block">
            <h4>{{ $t('请求头') }}</h4>
            <table class="api-table">
              <thead><tr><th>{{ $t('请求头') }}</th><th>{{ $t('必填') }}</th><th>{{ $t('说明') }}</th></tr></thead>
              <tbody>
                <tr v-for="item in endpoint.headers" :key="item.name">
                  <td><code>{{ item.name }}</code></td>
                  <td>{{ item.required ? $t('是') : $t('否') }}</td>
                  <td>{{ item.description }}</td>
                </tr>
              </tbody>
            </table>
          </div>
          <div v-if="endpoint.body?.length" class="api-block">
            <h4>{{ $t('请求体（JSON）') }}</h4>
            <table class="api-table">
              <thead><tr><th>{{ $t('字段') }}</th><th>{{ $t('类型') }}</th><th>{{ $t('必填') }}</th><th>{{ $t('说明') }}</th></tr></thead>
              <tbody>
                <tr v-for="item in endpoint.body" :key="item.name">
                  <td><code>{{ item.name }}</code></td>
                  <td>{{ item.type }}</td>
                  <td>{{ item.required ? $t('是') : $t('否') }}</td>
                  <td>{{ item.description }}</td>
                </tr>
              </tbody>
            </table>
          </div>
          <div class="api-block">
            <h4>{{ $t('响应字段（data）') }}</h4>
            <table class="api-table">
              <thead><tr><th>{{ $t('字段') }}</th><th>{{ $t('类型') }}</th><th>{{ $t('说明') }}</th></tr></thead>
              <tbody>
                <tr v-for="item in endpoint.response" :key="item.name">
                  <td><code>{{ item.name }}</code></td>
                  <td>{{ item.type }}</td>
                  <td>{{ item.description }}</td>
                </tr>
              </tbody>
            </table>
          </div>
          <div class="api-block">
            <h4>{{ $t('调用示例') }}</h4>
            <pre class="api-example">{{ endpoint.example }}</pre>
            <a-button type="text" size="small" @click="copyText(endpoint.example)"><CopyOutlined />{{ $t('复制') }}</a-button>
          </div>
          <ul v-if="endpoint.notes?.length" class="api-notes">
            <li v-for="note in endpoint.notes" :key="note">{{ note }}</li>
          </ul>
        </section>

        <section id="api-mcp-methods" class="api-reference__section">
          <header class="api-section-heading"><h3>{{ $t('MCP 方法参考') }}</h3><p>{{ $t('MCP 端点以 JSON-RPC 2.0 承载以下方法；数据服务以资源形式提供，Action/Function 以工具形式提供。') }}</p></header>
          <article v-for="item in ONTOLOGY_API_MCP_METHODS" :key="item.method" class="api-block">
            <h4>{{ item.method }} <span class="api-block__meta">{{ item.summary }}</span></h4>
            <div class="api-block--grid">
              <div>
                <span class="api-code-label">{{ $t('请求') }}</span>
                <pre class="api-example">{{ item.request }}</pre>
                <a-button type="text" size="small" @click="copyText(item.request)"><CopyOutlined />{{ $t('复制') }}</a-button>
              </div>
              <div>
                <span class="api-code-label">{{ $t('响应') }}</span>
                <pre class="api-example">{{ item.response }}</pre>
                <a-button type="text" size="small" @click="copyText(item.response)"><CopyOutlined />{{ $t('复制') }}</a-button>
              </div>
            </div>
          </article>
        </section>

        <section id="api-errors" class="api-reference__section">
          <header class="api-section-heading"><h3>{{ $t('错误码') }}</h3><p>{{ $t('REST 接口以 HTTP 状态码表达错误；MCP 以 JSON-RPC error.code 表达。') }}</p></header>
          <div class="api-block">
            <h4>{{ $t('HTTP 错误') }}</h4>
            <table class="api-table">
              <thead><tr><th>{{ $t('状态码') }}</th><th>{{ $t('场景') }}</th><th>{{ $t('消息示例') }}</th></tr></thead>
              <tbody>
                <tr v-for="item in ONTOLOGY_API_ERRORS" :key="`${item.status}-${item.scenario}`">
                  <td><a-tag color="red">{{ item.status }}</a-tag></td>
                  <td>{{ item.scenario }}</td>
                  <td><code>{{ item.message }}</code></td>
                </tr>
              </tbody>
            </table>
          </div>
          <div class="api-block">
            <h4>{{ $t('MCP JSON-RPC 错误') }}</h4>
            <table class="api-table">
              <thead><tr><th>{{ $t('错误码') }}</th><th>{{ $t('场景') }}</th><th>{{ $t('消息示例') }}</th></tr></thead>
              <tbody>
                <tr v-for="item in ONTOLOGY_API_MCP_ERRORS" :key="`${item.code}-${item.scenario}`">
                  <td><a-tag>{{ item.code }}</a-tag></td>
                  <td>{{ item.scenario }}</td>
                  <td><code>{{ item.message }}</code></td>
                </tr>
              </tbody>
            </table>
          </div>
        </section>
      </div>
    </div>
  </section>
</template>

<style scoped>
.api-reference { min-width: 0; padding: 8px 0 12px; color: #344054; font-size: 14px; }
.api-reference__header { display: flex; align-items: flex-start; justify-content: space-between; gap: 16px; margin-bottom: 12px; padding-bottom: 12px; border-bottom: 1px solid #e7ebf1; }
.api-reference__header > div { display: grid; gap: 3px; min-width: 0; }
.api-reference__kicker { display: inline-flex; align-items: center; gap: 6px; color: #5872a5; font-size: 11px; font-weight: 650; letter-spacing: .5px; }
.api-reference__header h2 { display: inline-flex; align-items: center; gap: 8px; margin: 0; color: #22304b; font-size: 19px; }
.api-reference__header p { margin: 0; color: #667085; font-size: 12px; }
.api-reference__header p code { color: #245dc7; font-size: 11px; }
.api-reference__concrete { display: grid; gap: 8px; margin-bottom: 12px; padding: 11px 12px; border: 1px solid #cfe3ff; border-radius: 7px; background: #f4f9ff; }
.api-reference__concrete header > div { display: grid; gap: 2px; }
.api-reference__concrete header strong { color: #1d3c78; font-size: 13px; }
.api-reference__concrete header span { color: #667085; font-size: 11px; }
.api-reference__concrete-grid { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 8px; }
.api-reference__concrete article { display: grid; gap: 5px; padding: 9px 10px; border: 1px solid #dbe7f8; border-radius: 6px; background: #fff; }
.concrete-heading { display: flex; align-items: center; justify-content: space-between; gap: 8px; }
.concrete-heading strong { color: #22304b; font-size: 12px; }
.concrete-endpoint { display: flex; align-items: center; justify-content: space-between; gap: 6px; min-width: 0; padding: 5px 7px; border-radius: 4px; background: #f4f6f8; }
.concrete-endpoint code { overflow: hidden; color: #475467; font-size: 10px; text-overflow: ellipsis; white-space: nowrap; }
.api-reference__layout { display: grid; grid-template-columns: 200px minmax(0, 1fr); gap: 20px; align-items: start; }
.api-reference__toc { position: sticky; top: 0; display: grid; gap: 2px; padding: 10px 8px; border: 1px solid #e7ebf1; border-radius: 8px; background: #fbfcfe; }
.api-reference__toc-label { padding: 2px 8px 6px; color: #8a95a6; font-size: 10px; font-weight: 700; letter-spacing: .5px; }
.api-reference__toc-item { display: block; overflow: hidden; padding: 7px 9px; border: 0; border-radius: 5px; background: transparent; color: #526176; cursor: pointer; font-size: 12px; text-align: left; text-overflow: ellipsis; white-space: nowrap; }
.api-reference__toc-item:hover { background: #f1f4fa; color: #344054; }
.api-reference__toc-item--active { background: #eef0ff; color: #4b46dc; font-weight: 700; }
.api-reference__content { display: grid; gap: 24px; min-width: 0; }
.api-reference__section { display: grid; gap: 10px; min-width: 0; scroll-margin-top: 10px; }
.api-section-heading { display: grid; gap: 3px; padding-bottom: 8px; border-bottom: 1px solid #edf0f4; }
.api-section-heading h3 { margin: 0; color: #22304b; font-size: 16px; }
.api-section-heading p { margin: 0; color: #718096; font-size: 12px; line-height: 1.6; }
.api-endpoint-title { display: flex; align-items: center; flex-wrap: wrap; gap: 8px; }
.api-endpoint-title h3 { font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; font-size: 14px; }
.api-path-row { display: flex; align-items: center; justify-content: space-between; gap: 8px; padding: 8px 10px; border-radius: 6px; background: #f4f6f8; }
.api-path-row code { overflow-x: auto; color: #245dc7; font-size: 12px; white-space: nowrap; }
.api-block { display: grid; gap: 6px; }
.api-block h4 { display: inline-flex; align-items: baseline; gap: 8px; margin: 0; color: #344054; font-size: 13px; }
.api-block__meta { color: #8a95a6; font-size: 11px; font-weight: 400; }
.api-block--grid { grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 12px; }
.api-block--grid > div { display: grid; gap: 5px; align-content: start; min-width: 0; }
.api-code-label { color: #8a95a6; font-size: 11px; }
.api-table { width: 100%; border-collapse: collapse; font-size: 12px; }
.api-table th, .api-table td { padding: 7px 9px; border: 1px solid #e7ebf1; text-align: left; vertical-align: top; }
.api-table th { background: #f6f8fb; color: #475467; font-weight: 650; white-space: nowrap; }
.api-table td { color: #526176; line-height: 1.6; }
.api-table td code { color: #245dc7; font-size: 11px; }
.api-example { margin: 0; padding: 10px 12px; overflow-x: auto; border-radius: 6px; background: #101828; color: #d0d5dd; font-size: 11px; line-height: 1.65; white-space: pre; }
.api-block .ant-btn { justify-self: start; padding-left: 0; font-size: 11px; }
.api-notes { display: grid; gap: 3px; margin: 0; padding-left: 18px; color: #667085; font-size: 12px; line-height: 1.6; }
@media (max-width: 1100px) {
  .api-reference__layout { grid-template-columns: 1fr; }
  .api-reference__toc { position: static; display: flex; flex-wrap: wrap; gap: 4px 8px; }
  .api-reference__toc-label { width: 100%; }
  .api-reference__toc-item { border: 1px solid #e3e8f2; background: #fff; }
  .api-reference__concrete-grid, .api-block--grid { grid-template-columns: 1fr; }
  .api-reference__header { flex-direction: column; }
}
</style>

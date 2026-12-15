<script setup>
import { computed, ref, watch } from 'vue'
import { CheckOutlined, EyeOutlined, PlayCircleOutlined, SendOutlined } from '@ant-design/icons-vue'
import { message } from 'ant-design-vue'
import api from '@/api'
import { t } from '@/i18n'

const props = defineProps({
  open: { type: Boolean, default: false },
  projectId: { type: [Number, String], default: 0 },
  ontologyId: { type: [Number, String], default: 0 },
  blueprint: { type: Object, default: null },
  version: { type: Object, default: null },
})
const emit = defineEmits(['update:open'])

function responseData(response) {
  let value = response
  for (let index = 0; index < 2; index += 1) {
    if (!value || typeof value !== 'object' || Array.isArray(value)
      || !Object.prototype.hasOwnProperty.call(value, 'data')) break
    value = value.data
  }
  return value ?? {}
}

function asRows(value) {
  return Array.isArray(value) ? value : []
}

function asObject(value, fallback = {}) {
  return value && typeof value === 'object' && !Array.isArray(value) ? value : fallback
}

function capabilityName(item, kind, key) {
  return item?.name_zh || item?.name_en || item?.name || key
}

const loading = ref(false)
const registry = ref(null)
const preview = ref(null)
const activePageIndex = ref(0)
const errorText = ref('')
const invokeOpen = ref(false)
const invokeLoading = ref(false)
const invokeTarget = ref(null)
const invokeInputsText = ref('{}')
const confirmOpen = ref(false)
const confirmTarget = ref(null)
const resultPanel = ref(null)

const pages = computed(() => {
  const definition = asObject(props.version?.definition)
  const sourcePages = asRows(definition.pages)
  return sourcePages.map((page, index) => ({
    key: String(page?.key || 'page_' + (index + 1)),
    title: String(page?.title || t('未命名页面')),
    object_key: String(page?.object_key || page?.entity_key || '').trim() || null,
    capabilities: asRows(page?.capabilities).map(item => ({
      kind: String(item?.kind || '').trim().toLowerCase(),
      key: String(item?.key || item?.action_key || item?.function_key || '').trim(),
    })).filter(item => item.key && (item.kind === 'action' || item.kind === 'function')),
  }))
})
const activePage = computed(() => pages.value[activePageIndex.value] || null)
const registryActions = computed(() => asRows(registry.value?.capabilities?.actions))
const registryFunctions = computed(() => asRows(registry.value?.capabilities?.functions))
const previewTables = computed(() => asRows(preview.value?.tables))
const pageTables = computed(() => {
  if (!activePage.value) return []
  const objectKey = activePage.value.object_key
  if (objectKey) {
    const matched = previewTables.value.filter(table => String(table.entity_key || '') === objectKey)
    return matched
  }
  return previewTables.value
})
const pageCapabilityItems = computed(() => {
  if (!activePage.value) return []
  return activePage.value.capabilities.map(item => {
    if (item.kind === 'action') {
      const found = registryActions.value.find(capability => String(capability.action_key || '') === item.key)
      return { kind: 'action', key: item.key, contract: found || null }
    }
    const found = registryFunctions.value.find(capability => String(capability.function_key || '') === item.key)
    return { kind: 'function', key: item.key, contract: found || null }
  })
})
const versionLabel = computed(() => props.version?.version_no === null || props.version?.version_no === undefined
  ? '-'
  : 'v' + props.version.version_no)

function tableColumns(table) {
  return asRows(table?.columns).map(column => ({
    title: column.label || column.key,
    key: column.key,
    render: record => String((record?.values && record.values[column.key]) ?? '-'),
  }))
}

function tableRows(table) {
  return asRows(table?.rows)
}

function inputTemplate(capability) {
  const schema = asObject(capability?.input_schema)
  const properties = asObject(schema.properties)
  const required = new Set(asRows(schema.required))
  const buildValue = (property, key) => {
    const type = String(property?.type || '').toLowerCase()
    if (property?.default !== undefined) return property.default
    if (property?.enum?.length) return property.enum[0]
    if (type === 'object') {
      const nested = asObject(property.properties)
      return Object.fromEntries(Object.keys(nested).map(childKey => (
        [childKey, buildValue(nested[childKey], childKey)]
      )))
    }
    if (type === 'array') return []
    if (type === 'boolean') return false
    if (type === 'number' || type === 'integer') return 0
    if (type === 'string') return required.has(key) ? '' : null
    return null
  }
  const skeleton = {}
  for (const key of Object.keys(properties)) {
    if (required.has(key)) skeleton[key] = buildValue(properties[key], key)
  }
  return JSON.stringify(skeleton, null, 2)
}

async function loadPreview() {
  if (!props.open || !props.projectId || !props.ontologyId || !props.version) return
  loading.value = true
  errorText.value = ''
  activePageIndex.value = 0
  resultPanel.value = null
  try {
    const registryResponse = await api.ontology.getRegistry(
      Number(props.projectId),
      Number(props.ontologyId),
      { version_id: props.version.ontology_version_id },
    )
    registry.value = responseData(registryResponse)
  } catch (error) {
    registry.value = null
    errorText.value = error?.response?.data?.detail || error?.message || t('该蓝图版本对应的 Registry 读取失败')
  }
  try {
    const previewResponse = await api.ontology.generateDataPreview(
      Number(props.projectId),
      Number(props.ontologyId),
      { page: 1, page_size: 20, force_refresh: false },
    )
    preview.value = responseData(previewResponse)
  } catch (error) {
    preview.value = null
    if (!errorText.value) {
      errorText.value = error?.response?.data?.detail || error?.message || t('本体数据预览读取失败')
    }
  } finally {
    loading.value = false
  }
}

function openInvoke(item) {
  if (!item.contract) {
    message.warning(t('该能力不在当前版本的 Registry 中，无法试运行'))
    return
  }
  invokeTarget.value = item
  invokeInputsText.value = inputTemplate(item.contract)
  invokeOpen.value = true
}

async function submitInvoke() {
  if (!invokeTarget.value) return
  let inputs
  try {
    inputs = JSON.parse(String(invokeInputsText.value || '{}').trim())
  } catch {
    message.error(t('调用输入必须是合法 JSON'))
    return
  }
  invokeLoading.value = true
  try {
    const response = await api.ontology.invokeManagerCapability(
      Number(props.projectId),
      Number(props.ontologyId),
      {
        ontology_version_id: props.version.ontology_version_id,
        capability_kind: invokeTarget.value.kind,
        capability_key: invokeTarget.value.key,
        inputs,
        entity_key: activePage.value?.object_key || null,
        source_consumer_key: null,
        confirmed: false,
      },
    )
    const result = responseData(response)
    resultPanel.value = result
    const needsConfirm = String(result?.status || '').toLowerCase() === 'waiting_confirmation'
      || result?.requires_confirmation === true
      || result?.confirmation_required === true
    if (needsConfirm) {
      confirmTarget.value = invokeTarget.value
      confirmOpen.value = true
    } else {
      message.success(t('能力执行完成'))
    }
    invokeOpen.value = false
  } catch (error) {
    resultPanel.value = { error: error?.response?.data?.detail || error?.message || t('调用失败') }
    invokeOpen.value = false
  } finally {
    invokeLoading.value = false
  }
}

async function submitConfirm() {
  if (!confirmTarget.value) return
  const target = confirmTarget.value
  invokeLoading.value = true
  try {
    const response = await api.ontology.invokeManagerCapability(
      Number(props.projectId),
      Number(props.ontologyId),
      {
        ontology_version_id: props.version.ontology_version_id,
        capability_kind: target.kind,
        capability_key: target.key,
        inputs: resultPanel.value?.inputs || {},
        entity_key: activePage.value?.object_key || null,
        source_consumer_key: null,
        confirmed: true,
      },
    )
    resultPanel.value = responseData(response)
    message.success(t('Action 已确认执行'))
    confirmOpen.value = false
  } catch (error) {
    message.error(error?.response?.data?.detail || error?.message || t('Action 确认执行失败'))
  } finally {
    invokeLoading.value = false
  }
}

function redactValue(value, key = '') {
  const sensitive = /password|secret|token|credential|authorization|api[_-]?key/i.test(String(key))
  if (sensitive) return '***'
  if (Array.isArray(value)) return value.map(item => redactValue(item))
  if (!value || typeof value !== 'object') return value
  return Object.fromEntries(Object.entries(value).map(([childKey, childValue]) => (
    [childKey, redactValue(childValue, childKey)]
  )))
}

function statusColor(status) {
  const value = String(status || '').toLowerCase()
  if (['success', 'succeeded', 'completed'].includes(value)) return 'green'
  if (['waiting_confirmation', 'pending'].includes(value)) return 'gold'
  if (['failed', 'error'].includes(value)) return 'red'
  return 'default'
}

function statusLabel(status) {
  const labels = {
    success: t('成功'), succeeded: t('成功'), completed: t('完成'),
    waiting_confirmation: t('待确认'), pending: t('待处理'),
    failed: t('失败'), error: t('失败'),
  }
  return labels[String(status || '').toLowerCase()] || status || t('未标记')
}

watch(
  () => [props.open, props.version],
  () => {
    if (props.open) void loadPreview()
  },
  { immediate: true },
)
</script>

<template>
  <a-drawer
    :open="open"
    :title="$t('应用蓝图预览')"
    width="min(1080px, 94vw)"
    :footer="null"
    @close="emit('update:open', false)"
  >
    <a-spin :spinning="loading">
      <template v-if="version">
        <header class="preview-head">
          <div class="preview-head-main">
            <strong>{{ blueprint?.display_name || blueprint?.name || $t('未命名蓝图') }}</strong>
            <a-tag color="blue">{{ versionLabel }}</a-tag>
            <span>{{ $t('绑定本体版本 #\u007b0\u007d', [version.ontology_version_id]) }}</span>
            <span class="preview-hash">{{ $t('内容指纹 \u007b0\u007d', [String(version.content_hash || '-').slice(0, 12)]) }}</span>
          </div>
          <span class="preview-hint">{{ $t('这是发布版本的真实渲染效果；操作按钮按该版本的 Registry 契约生成。') }}</span>
        </header>

        <a-alert v-if="errorText" type="warning" show-icon :message="errorText" />

        <div v-if="pages.length" class="preview-layout">
          <nav class="preview-page-nav" :aria-label="$t('蓝图页面')">
            <button
              v-for="(page, index) in pages"
              :key="page.key"
              type="button"
              class="preview-page-item"
              :class="{ 'preview-page-item--active': index === activePageIndex }"
              @click="activePageIndex = index"
            >
              <EyeOutlined />
              <span>{{ page.title }}</span>
              <small v-if="page.object_key">{{ page.object_key }}</small>
            </button>
          </nav>

          <main v-if="activePage" class="preview-page">
            <header class="preview-page-head">
              <h3>{{ activePage.title }}</h3>
              <a-tag v-if="activePage.object_key">{{ activePage.object_key }}</a-tag>
              <a-tag v-else color="default">{{ $t('未指定对象（展示全部数据）') }}</a-tag>
            </header>

            <section class="preview-section">
              <h4>{{ $t('数据预览') }}</h4>
              <div v-if="pageTables.length" class="preview-table-list">
                <article v-for="table in pageTables" :key="table.key" class="preview-table">
                  <header>
                    <strong>{{ table.entity_name || table.entity_key }}</strong>
                    <span>{{ $t('\u007b0\u007d · \u007b1\u007d · \u007b2\u007d 行样例', [table.datasource_name, table.source_table, table.rows?.length || 0]) }}</span>
                  </header>
                  <a-table
                    size="small"
                    :columns="tableColumns(table)"
                    :data-source="tableRows(table)"
                    row-key="key"
                    :pagination="false"
                    :scroll="{ x: 'max-content' }"
                  />
                </article>
              </div>
              <a-empty v-else :image="false" :description="$t('该对象暂无可预览数据（可能还没有可执行映射规则）')" />
            </section>

            <section class="preview-section">
              <h4>{{ $t('页面能力') }}</h4>
              <div v-if="pageCapabilityItems.length" class="preview-capability-bar">
                <a-tooltip
                  v-for="item in pageCapabilityItems"
                  :key="item.kind + ':' + item.key"
                  :title="item.contract?.description || item.key"
                >
                  <a-button
                    :type="item.kind === 'action' ? 'primary' : 'default'"
                    :danger="item.kind === 'action'"
                    :disabled="!item.contract"
                    @click="openInvoke(item)"
                  >
                    <component :is="item.kind === 'action' ? CheckOutlined : PlayCircleOutlined" />
                    {{ item.contract ? (item.contract.name_zh || item.contract.name_en || item.key) : item.key + $t('（未发布）') }}
                  </a-button>
                </a-tooltip>
              </div>
              <a-empty v-else :image="false" :description="$t('该页面没有配置能力')" />
            </section>

            <section v-if="resultPanel" class="preview-section">
              <h4>{{ $t('最近执行结果') }}</h4>
              <header class="preview-result-head">
                <a-tag :color="statusColor(resultPanel.status)">{{ statusLabel(resultPanel.status) }}</a-tag>
              </header>
              <pre class="preview-result-pre">{{ JSON.stringify(redactValue(resultPanel), null, 2) }}</pre>
            </section>
          </main>
        </div>
        <a-empty v-else :image="false" :description="$t('这份蓝图定义还没有页面')" />
      </template>
    </a-spin>

    <a-modal
      v-model:open="invokeOpen"
      :title="invokeTarget ? (invokeTarget.contract?.name_zh || invokeTarget.contract?.name_en || invokeTarget.key) : $t('调用能力')"
      :ok-text="$t('执行')"
      :cancel-text="$t('取消')"
      :confirm-loading="invokeLoading"
      @ok="submitInvoke"
    >
      <a-form layout="vertical">
        <a-form-item :label="$t('调用输入')" required>
          <a-textarea v-model:value="invokeInputsText" :rows="8" class="json-input" />
          <span class="form-hint">{{ $t('已按能力输入定义生成模板，替换为真实业务值后执行。') }}</span>
        </a-form-item>
      </a-form>
    </a-modal>

    <a-modal
      v-model:open="confirmOpen"
      :title="$t('确认执行 Action')"
      :ok-text="$t('确认提交')"
      :cancel-text="$t('取消')"
      :confirm-loading="invokeLoading"
      @ok="submitConfirm"
    >
      <a-alert type="warning" show-icon :message="$t('该 Action 将执行写操作')" :description="$t('已完成前置校验，确认后按当前蓝图绑定的本体版本实际提交。')" />
    </a-modal>
  </a-drawer>
</template>

<style scoped>
.preview-head { display: flex; align-items: flex-start; justify-content: space-between; gap: 12px; margin-bottom: 12px; }
.preview-head-main { display: flex; align-items: center; flex-wrap: wrap; gap: 8px; min-width: 0; }
.preview-head-main strong { color: #22304b; font-size: 15px; }
.preview-head-main span { color: #7a8495; font-size: 12px; }
.preview-head-main .preview-hash { color: #98a2b3; font-size: 11px; }
.preview-hint { color: #98a2b3; font-size: 11px; text-align: right; }
.preview-layout { display: grid; grid-template-columns: 200px minmax(0, 1fr); gap: 14px; margin-top: 12px; }
.preview-page-nav { display: grid; align-content: start; gap: 4px; padding-right: 10px; border-right: 1px solid #e7ebf1; }
.preview-page-item { display: grid; grid-template-columns: 16px minmax(0, 1fr); gap: 2px 6px; align-items: center; padding: 8px 9px; border: 0; border-radius: 5px; background: transparent; color: #667085; cursor: pointer; text-align: left; }
.preview-page-item:hover { background: #f1f4fa; }
.preview-page-item--active { background: #eaf0ff; color: #245dc7; }
.preview-page-item span { overflow: hidden; font-size: 13px; font-weight: 600; text-overflow: ellipsis; white-space: nowrap; }
.preview-page-item small { grid-column: 2; overflow: hidden; color: #98a2b3; font-size: 11px; text-overflow: ellipsis; white-space: nowrap; }
.preview-page { min-width: 0; }
.preview-page-head { display: flex; align-items: center; gap: 8px; margin-bottom: 12px; }
.preview-page-head h3 { margin: 0; color: #22304b; font-size: 16px; }
.preview-section { margin-bottom: 16px; }
.preview-section h4 { margin: 0 0 8px; color: #7a8495; font-size: 11px; font-weight: 700; }
.preview-table-list { display: grid; gap: 10px; }
.preview-table { border: 1px solid #e7ebf1; border-radius: 6px; }
.preview-table > header { display: flex; align-items: center; justify-content: space-between; gap: 8px; padding: 8px 10px; border-bottom: 1px solid #edf0f4; }
.preview-table > header strong { color: #344054; font-size: 12px; }
.preview-table > header span { color: #98a2b3; font-size: 11px; }
.preview-capability-bar { display: flex; flex-wrap: wrap; gap: 8px; }
.preview-result-head { margin-bottom: 8px; }
.preview-result-pre { max-height: 280px; margin: 0; padding: 10px; overflow: auto; border-radius: 4px; background: #101828; color: #d0d5dd; font-size: 11px; line-height: 1.5; white-space: pre-wrap; word-break: break-word; }
.json-input { font-family: Consolas, 'Courier New', monospace; font-size: 12px; }
.form-hint { color: #98a2b3; font-size: 11px; }
@media (max-width: 760px) { .preview-layout { grid-template-columns: 1fr; } .preview-page-nav { border-right: 0; border-bottom: 1px solid #e7ebf1; padding: 0 0 8px; } }
</style>

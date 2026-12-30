<template>
  <a-modal
    :open="open"
    :title="isEdit ? $t('编辑接口提供方') : $t('配置接口提供方')"
    width="980px"
    :confirm-loading="saving"
    :ok-text="$t('保存配置')"
    :cancel-text="$t('取消')"
    wrap-class-name="workbench-api-provider-modal"
    @update:open="$emit('update:open', $event)"
    @ok="submit"
  >
    <a-alert
      type="info"
      show-icon
      class="api-provider-intro"
      :message="$t('一般只需填写提供方名称、API 根地址、数据请求路径和认证参数，其余字段都有默认值，可稍后调整。')"
    />
    <a-tabs v-model:active-key="activeTab" size="small" class="api-provider-tabs">
      <a-tab-pane key="basic" :tab="$t('基本信息')">
        <p class="pane-hint">{{ $t('先给这个接口提供方起个名字并填写接口根地址；标识留空会自动生成。') }}</p>
        <div class="api-provider-grid">
          <a-form-item class="field-span-7" :label="$t('提供方名称')" required :extra="$t('只在当前项目内可见，建议写清接口来源和用途。')">
            <a-input v-model:value="form.label" :placeholder="$t('例如：客户业务接口')" @change="onLabelChange" />
          </a-form-item>
          <a-form-item
            class="field-span-5"
            :label="$t('提供方标识')"
            :extra="isEdit ? $t('标识创建后不可修改') : $t('只允许小写字母、数字和下划线；留空自动生成。')"
          >
            <a-input v-model:value="form.providerKey" :disabled="isEdit" :placeholder="$t('留空自动生成，例如 customer_api')">
              <template #addonAfter>
                <a-button v-if="!isEdit" type="link" size="small" @click="generateProviderKey">{{ $t('自动生成') }}</a-button>
              </template>
            </a-input>
          </a-form-item>
          <a-form-item
            class="field-span-8"
            :label="$t('API 根地址')"
            required
            :extra="$t('例如 https://api.example.com，不含接口路径；正式环境必须使用 HTTPS，内网联调可勾选下方开关。')"
          >
            <a-input v-model:value="form.baseUrl" placeholder="https://api.example.com" />
          </a-form-item>
          <a-form-item class="field-span-4" :label="$t('数据时区')" :extra="$t('增量时间字段按此时区解释。')">
            <a-select v-model:value="form.sourceTimezone" mode="combobox" show-search :options="timezoneOptions" placeholder="Asia/Shanghai" />
          </a-form-item>
          <a-form-item class="field-span-12 field-compact" :label="$t('本地联调')">
            <a-checkbox v-model:checked="form.allowInsecureHttp"> {{ $t('允许开发环境内网 HTTP') }} </a-checkbox>
            <div class="field-help"> {{ $t('仅用于本机或内网联调；正式环境应使用 HTTPS，并保持关闭。') }} </div>
          </a-form-item>
        </div>
      </a-tab-pane>

      <a-tab-pane key="request" :tab="$t('请求配置')">
        <p class="pane-hint"> {{ $t('描述如何读取一类数据：请求路径支持 \u007b\u007bresource_id\u007d\u007d 占位符；分页参数只在选择对应分页模式时填写，增量参数只在填写了增量时间字段后出现。') }} </p>
        <div class="api-provider-grid">
          <a-form-item class="field-span-4" :label="$t('资源名称')" :extra="$t('给要读取的数据起个名字，例如：客户。')">
            <a-input v-model:value="form.resourceName" :placeholder="$t('例如：客户')" />
          </a-form-item>
          <a-form-item class="field-span-3 api-provider-select-field" :label="$t('请求方法')">
            <a-select v-model:value="form.method" :options="methodOptions" />
          </a-form-item>
          <a-form-item
            class="field-span-5"
            :label="$t('数据请求路径')"
            required
            :extra="$t('支持 \u007b0\u007d 占位符，运行时替换为所选资源。', ['{{resource_id}}'])"
          >
            <a-input v-model:value="form.resourcePath" :placeholder="$t('/v1/customers 或 /v3/resources/\u007b\u007bresource_id\u007d\u007d/rows')" />
          </a-form-item>
          <a-form-item class="field-span-4" :label="$t('记录列表路径')" :extra="$t('响应中记录所在的 JSON 路径；留空表示响应根数组。')">
            <a-input v-model:value="form.recordPath" :placeholder="$t('data.items；留空表示响应根数组')" />
          </a-form-item>
          <a-form-item
            class="field-span-3"
            :label="$t('行记录 ID 字段')"
            :extra="$t('行数据里的稳定记录 ID（去重与增量游标用），例如 _id / id / rowId；明道云等系统通常是 _id。留空按 id 处理，取不到时自动回退 _id/rowId。')"
          >
            <a-input v-model:value="form.idField" placeholder="id" />
          </a-form-item>
          <a-form-item class="field-span-5" :label="$t('增量时间字段')" :extra="$t('例如 updated_at；填写后自动获得定时增量能力，不填则只支持全量读取。')">
            <a-input v-model:value="form.updatedAtField" placeholder="updated_at" />
          </a-form-item>
          <a-form-item class="field-span-4" :label="$t('分页模式')" :extra="$t('接口一次返回全部数据时选择“不分页”。')">
            <a-select v-model:value="form.paginationMode" :options="paginationOptions" />
          </a-form-item>
          <template v-if="form.paginationMode === 'page'">
            <a-form-item class="field-span-3" :label="$t('页码参数')">
              <a-input v-model:value="form.pageParam" placeholder="page" />
            </a-form-item>
            <a-form-item class="field-span-3" :label="$t('每页数量参数')">
              <a-input v-model:value="form.pageSizeParam" placeholder="page_size" />
            </a-form-item>
            <a-form-item class="field-span-6" :label="$t('总数路径')" :extra="$t('响应里总记录数的 JSON 路径；用于进度显示，可不填。')">
              <a-input v-model:value="form.totalPath" placeholder="data.total" />
            </a-form-item>
          </template>
          <template v-if="form.paginationMode === 'offset'">
            <a-form-item class="field-span-3" :label="$t('偏移参数')">
              <a-input v-model:value="form.offsetParam" placeholder="offset" />
            </a-form-item>
            <a-form-item class="field-span-3" :label="$t('总数路径')" :extra="$t('响应里总记录数的 JSON 路径，可不填。')">
              <a-input v-model:value="form.totalPath" placeholder="data.total" />
            </a-form-item>
          </template>
          <template v-if="form.paginationMode === 'cursor'">
            <a-form-item class="field-span-3" :label="$t('游标参数')">
              <a-input v-model:value="form.cursorParam" placeholder="cursor" />
            </a-form-item>
            <a-form-item class="field-span-3" :label="$t('下一页游标路径')" :extra="$t('响应里下一页游标的 JSON 路径。')">
              <a-input v-model:value="form.nextCursorPath" placeholder="data.next_cursor" />
            </a-form-item>
          </template>
          <template v-if="String(form.updatedAtField || '').trim()">
            <a-form-item class="field-span-4 api-provider-input-field" :label="$t('增量起点参数')" :extra="$t('请求中 \u007b0\u007d 的参数名，例如 updated_after。', ['{{lower_bound}}'])">
              <a-input v-model:value="form.lowerBoundParam" placeholder="updated_after" />
            </a-form-item>
            <a-form-item class="field-span-4" :label="$t('增量终点参数')" :extra="$t('请求中 \u007b0\u007d 的参数名，例如 updated_before。', ['{{upper_bound}}'])">
              <a-input v-model:value="form.upperBoundParam" placeholder="updated_before" />
            </a-form-item>
          </template>
        </div>
      </a-tab-pane>

      <a-tab-pane key="auth" :tab="$t('认证参数')">
        <p class="pane-hint"> {{ $t('把密钥定义成参数，系统会加密保存真实值。请求头、查询参数和请求体 JSON 中用 \u007b\u007b参数标识\u007d\u007d 引用；绑定路径表示该值注入的位置，例如 headers.Authorization。没有认证要求的接口可以留空。') }} </p>
        <div class="auth-presets">
          <span class="auth-presets-label">{{ $t('快捷添加：') }}</span>
          <a-button size="small" @click="addAuthFieldPreset('bearer')">
            <PlusOutlined /> Bearer Token
          </a-button>
          <a-button size="small" @click="addAuthFieldPreset('api_key')">
            <PlusOutlined /> API Key
          </a-button>
          <a-button size="small" @click="addAuthFieldPreset('sign')">
            <PlusOutlined /> {{ $t('签名参数') }} </a-button>
        </div>
        <div v-if="form.authFields.length" class="auth-list">
          <div v-for="(field, index) in form.authFields" :key="field.id" class="auth-row">
            <a-input v-model:value="field.key" :placeholder="$t('参数标识，例如 app_key')" />
            <a-input v-model:value="field.label" :placeholder="$t('显示名称，例如 AppKey')" />
            <a-select v-model:value="field.control" :options="controlOptions" />
            <a-input v-model:value="field.binding" :placeholder="$t('绑定路径，例如 headers.Authorization')" />
            <a-input-password v-model:value="field.value" :placeholder="field.hasValue ? $t('已配置，留空保持不变') : $t('填写参数值')" />
            <a-tooltip :title="$t('保存时该参数必须填写')">
              <a-switch v-model:checked="field.required" :checked-children="$t('必填')" :un-checked-children="$t('可选')" />
            </a-tooltip>
            <a-tooltip :title="$t('密钥会被加密保存，且不会在页面回显')">
              <a-switch v-model:checked="field.secret" :checked-children="$t('密钥')" :un-checked-children="$t('公开')" />
            </a-tooltip>
            <a-tooltip :title="$t('删除参数')">
              <a-button type="text" danger shape="circle" @click="removeAuthField(index)">
                <DeleteOutlined />
              </a-button>
            </a-tooltip>
          </div>
        </div>
        <div v-else class="auth-empty"> {{ $t('还没有认证参数。没有认证要求的接口可以直接保存；需要时点击上方快捷添加。') }} </div>
      </a-tab-pane>

      <a-tab-pane key="advanced" :tab="$t('高级操作')">
        <p class="pane-hint"> {{ $t('以下配置通常保持默认即可，只有接口响应结构与常见约定不同时才需要调整。填写的 JSON 模板支持 \u007b\u007bpage\u007d\u007d、\u007b\u007bpage_size\u007d\u007d、\u007b\u007boffset\u007d\u007d、\u007b\u007bcursor\u007d\u007d、\u007b\u007blower_bound\u007d\u007d、\u007b\u007bupper_bound\u007d\u007d 运行时占位符。') }} </p>
        <a-collapse v-model:active-key="advancedActiveKeys" ghost class="api-provider-collapse">
          <a-collapse-panel key="request-json" :header="$t('请求头 / 查询参数 / 请求体 JSON（可选）')">
            <div class="api-provider-grid">
              <a-form-item class="field-span-4" :label="$t('请求头 JSON')" :extra="$t('只填非敏感值；密钥用 \u007b\u007b参数标识\u007d\u007d 引用。')">
                <a-textarea v-model:value="form.headersJson" :auto-size="{ minRows: 3, maxRows: 7 }" placeholder='{"Accept":"application/json"}' />
              </a-form-item>
              <a-form-item class="field-span-4" :label="$t('查询参数 JSON')" :extra="$t('固定查询参数；密钥用 \u007b\u007b参数标识\u007d\u007d 引用。')">
                <a-textarea v-model:value="form.queryJson" :auto-size="{ minRows: 3, maxRows: 7 }" placeholder="{}" />
              </a-form-item>
              <a-form-item class="field-span-4" :label="$t('请求体 JSON')" :extra="$t('POST 请求体模板，分页和增量用运行时占位符。')">
                <a-textarea v-model:value="form.bodyJson" :auto-size="{ minRows: 3, maxRows: 7 }" placeholder='{"pageIndex":"{{page}}"}' />
              </a-form-item>
            </div>
          </a-collapse-panel>
          <a-collapse-panel key="discovery" :header="$t('资源发现（可选）')">
            <div class="api-provider-grid">
              <a-form-item class="field-span-6" :label="$t('资源发现路径')" :extra="$t('配置后可在数据来源里一键发现资源列表；不填则需要手工输入资源 ID。')">
                <a-input v-model:value="form.discoveryPath" :placeholder="$t('例如 /v1/resources')" />
              </a-form-item>
              <a-form-item class="field-span-3 api-provider-select-field" :label="$t('发现方法')">
                <a-select v-model:value="form.discoveryMethod" :options="methodOptions" />
              </a-form-item>
              <a-form-item class="field-span-3" :label="$t('发现记录路径')">
                <a-input v-model:value="form.discoveryRecordPath" placeholder="data.items" />
              </a-form-item>
              <a-form-item class="field-span-4" :label="$t('资源 ID 字段')">
                <a-input v-model:value="form.discoveryIdField" :placeholder="$t('id 或 resource_id')" />
              </a-form-item>
              <a-form-item class="field-span-4" :label="$t('资源名称字段')">
                <a-input v-model:value="form.discoveryNameField" :placeholder="$t('name 或 title')" />
              </a-form-item>
              <a-form-item class="field-span-4" :label="$t('资源类型字段')">
                <a-input v-model:value="form.discoveryTypeField" :placeholder="$t('可选，例如 type')" />
              </a-form-item>
              <a-form-item class="field-span-12" :label="$t('资源发现扩展 JSON')" :extra="$t('补充发现请求体、查询参数或分页配置，例如 \u007b\u0022path\u0022:\u0022/v1/resources\u0022,\u0022method\u0022:\u0022GET\u0022\u007d。')">
                <a-textarea v-model:value="form.discoveryJson" :auto-size="{ minRows: 3, maxRows: 7 }" :placeholder="$t('可选：补充发现请求体、查询参数或分页配置')" />
              </a-form-item>
            </div>
          </a-collapse-panel>
          <a-collapse-panel key="schema" :header="$t('Schema 读取（可选）')">
            <div class="api-provider-grid">
              <a-form-item class="field-span-6" :label="$t('Schema 路径')" :extra="$t('配置后可自动读取字段结构；不填则只做采样预览。')">
                <a-input v-model:value="form.schemaPath" :placeholder="$t('例如 /v1/resources/\u007b\u007bresource_id\u007d\u007d/fields')" />
              </a-form-item>
              <a-form-item class="field-span-3" :label="$t('Schema 方法')">
                <a-select v-model:value="form.schemaMethod" :options="methodOptions" />
              </a-form-item>
              <a-form-item class="field-span-3" :label="$t('Schema 记录路径')">
                <a-input v-model:value="form.schemaRecordPath" placeholder="data.fields" />
              </a-form-item>
              <a-form-item class="field-span-3" :label="$t('字段 ID 字段')">
                <a-input v-model:value="form.schemaIdField" :placeholder="$t('id 或 code')" />
              </a-form-item>
              <!-- 双身份（2026-10-15，2026-10-20 增强）：稳定引用用字段 ID，行数据取值用
                   显式 source_key（如 alias）或字段定义里的 alias/name/code 自动回退。 -->
              <a-form-item
                class="field-span-3"
                :label="$t('行数据 key 字段')"
                :extra="$t('字段定义中对应实际行数据 key 的属性（如 alias）；留空时自动按 alias/name/code 回退。明道云这类「字段 ID ≠ 行数据 key」的接口必须能对上，否则采样与校验会取到空值。')"
              >
                <a-input v-model:value="form.schemaSourceKeyField" :placeholder="$t('可选，例如 alias')" />
              </a-form-item>
              <a-form-item class="field-span-3" :label="$t('稳定身份字段 ID')" :extra="$t('填写 Schema 中的稳定字段 ID；若数据请求的记录 ID 配置使用 alias，系统会自动反查。')">
                <a-input v-model:value="form.schemaIdentityField" :placeholder="$t('可选，例如 rowid')" />
              </a-form-item>
              <a-form-item class="field-span-3" :label="$t('字段名称字段')">
                <a-input v-model:value="form.schemaNameField" :placeholder="$t('name 或 label')" />
              </a-form-item>
              <a-form-item class="field-span-3" :label="$t('字段类型字段')">
                <a-input v-model:value="form.schemaTypeField" :placeholder="$t('type 或 data_type')" />
              </a-form-item>
              <a-form-item class="field-span-3" :label="$t('可空字段')">
                <a-input v-model:value="form.schemaNullableField" :placeholder="$t('可选，例如 nullable')" />
              </a-form-item>
              <a-form-item class="field-span-12" :label="$t('Schema 扩展 JSON')" :extra="$t('补充字段定义请求体、查询参数或分页配置。')">
                <a-textarea v-model:value="form.schemaJson" :auto-size="{ minRows: 3, maxRows: 7 }" :placeholder="$t('可选：补充字段定义请求体、查询参数或分页配置')" />
              </a-form-item>
            </div>
          </a-collapse-panel>
        </a-collapse>
        <a-alert
          type="info"
          show-icon
          :message="$t('系统不内置厂商接口配置；本页面由项目用户定义 Provider。请求头、查询参数和请求体中的密钥必须引用认证参数模板。保存后，该接口提供方只在当前项目中可用；数据来源和定时同步都引用已保存的版本。')"
        />
      </a-tab-pane>
    </a-tabs>
  </a-modal>
</template>

<script setup>
import { computed, reactive, ref, watch } from 'vue'
import { message } from 'ant-design-vue'
import { DeleteOutlined, PlusOutlined } from '@ant-design/icons-vue'
import api from '@/api'
import { t } from '@/i18n'

const props = defineProps({
  open: { type: Boolean, default: false },
  projectId: { type: [Number, String], default: null },
  definition: { type: Object, default: null },
})

const emit = defineEmits(['update:open', 'saved'])
const methodOptions = [
  { label: 'GET', value: 'GET' },
  { label: 'POST', value: 'POST' },
  { label: 'PUT', value: 'PUT' },
  { label: 'PATCH', value: 'PATCH' },
]
const controlOptions = [
  { label: t('文本'), value: 'text' },
  { label: t('密码'), value: 'password' },
  { label: 'JSON', value: 'json' },
]
const paginationOptions = [
  { label: t('不分页'), value: 'none' },
  { label: t('页码分页'), value: 'page' },
  { label: t('偏移分页'), value: 'offset' },
  { label: t('游标分页'), value: 'cursor' },
]
const timezoneOptions = [
  { label: t('Asia/Shanghai（中国标准时间）'), value: 'Asia/Shanghai' },
  { label: t('UTC（协调世界时）'), value: 'UTC' },
  { label: t('Asia/Tokyo（日本）'), value: 'Asia/Tokyo' },
  { label: t('Asia/Singapore（新加坡）'), value: 'Asia/Singapore' },
  { label: t('Europe/London（英国）'), value: 'Europe/London' },
  { label: t('America/New_York（美东）'), value: 'America/New_York' },
  { label: t('America/Los_Angeles（美西）'), value: 'America/Los_Angeles' },
]
const authFieldPresets = {
  bearer: { key: 'token', label: t('访问令牌'), control: 'password', binding: 'headers.Authorization', required: true, secret: true },
  api_key: { key: 'api_key', label: 'API Key', control: 'password', binding: 'headers.X-Api-Key', required: true, secret: true },
  sign: { key: 'sign', label: t('签名'), control: 'password', binding: 'headers.X-Sign', required: true, secret: true },
}
const saving = ref(false)
const activeTab = ref('basic')
const advancedActiveKeys = ref([])
const keyWasAutoGenerated = ref(false)
const form = reactive(emptyForm())
const isEdit = computed(() => Boolean(props.definition?.id || props.definition?.provider_definition_id))

function emptyForm() {
  return {
    label: '',
    providerKey: '',
    baseUrl: '',
    allowInsecureHttp: false,
    resourceName: '',
    resourcePath: '',
    method: 'GET',
    recordPath: 'data.items',
    idField: 'id',
    updatedAtField: '',
    sourceTimezone: 'Asia/Shanghai',
    paginationMode: 'none',
    pageParam: 'page',
    pageSizeParam: 'page_size',
    offsetParam: 'offset',
    cursorParam: 'cursor',
    totalPath: '',
    nextCursorPath: '',
    lowerBoundParam: '',
    upperBoundParam: '',
    headersJson: '{}',
    queryJson: '{}',
    bodyJson: '{}',
    discoveryPath: '',
    discoveryMethod: 'GET',
    discoveryRecordPath: '',
    discoveryIdField: 'id',
    discoveryNameField: 'name',
    discoveryTypeField: '',
    discoveryJson: '',
    schemaPath: '',
    schemaMethod: 'GET',
    schemaRecordPath: '',
    schemaIdField: 'id',
    schemaSourceKeyField: '',
    schemaIdentityField: '',
    schemaNameField: 'name',
    schemaTypeField: 'type',
    schemaNullableField: '',
    schemaJson: '',
    authFields: [],
  }
}

function slugify(value) {
  return String(value || '')
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, '_')
    .replace(/^_+|_+$/g, '')
}

function randomKeySuffix() {
  return Math.random().toString(36).slice(2, 8)
}

function generateProviderKey() {
  const slug = slugify(form.label)
  form.providerKey = slug && slug.length >= 3 ? slug.slice(0, 90) : `api_${randomKeySuffix()}`
  keyWasAutoGenerated.value = true
}

function onLabelChange() {
  if (isEdit.value) return
  if (!String(form.providerKey || '').trim() || keyWasAutoGenerated.value) {
    generateProviderKey()
  }
}

function parseJson(value, label, fallback = {}) {
  if (!String(value || '').trim()) return fallback
  try {
    const parsed = JSON.parse(value)
    if (!parsed || typeof parsed !== 'object' || Array.isArray(parsed)) throw new Error(t('必须是 JSON 对象'))
    return parsed
  } catch (error) {
    throw new Error(t('{0}格式不正确：{1}', [label, error.message]))
  }
}

function stringify(value, fallback = '') {
  return value && typeof value === 'object' && Object.keys(value).length
    ? JSON.stringify(value, null, 2)
    : fallback
}

function hydrate(definition = {}) {
  Object.assign(form, emptyForm())
  activeTab.value = 'basic'
  advancedActiveKeys.value = []
  keyWasAutoGenerated.value = false
  const spec = definition.runtime_spec || {}
  const pagination = spec.pagination || {}
  const incremental = spec.incremental || {}
  const discovery = spec.discovery || {}
  const schema = spec.schema || {}
  Object.assign(form, {
    label: definition.label || '',
    providerKey: definition.provider_key || '',
    baseUrl: spec.base_url || '',
    allowInsecureHttp: Boolean(spec.allow_insecure_http),
    resourceName: spec.resource_name || '',
    resourcePath: spec.resource_path || '',
    method: spec.method || 'GET',
    recordPath: spec.record_path === undefined ? 'data.items' : String(spec.record_path || ''),
    idField: spec.id_field || 'id',
    updatedAtField: spec.updated_at_field || '',
    sourceTimezone: spec.source_timezone || 'Asia/Shanghai',
    paginationMode: pagination.mode || 'none',
    pageParam: pagination.page_param || 'page',
    pageSizeParam: pagination.page_size_param || 'page_size',
    offsetParam: pagination.offset_param || 'offset',
    cursorParam: pagination.cursor_param || 'cursor',
    totalPath: pagination.total_path || '',
    nextCursorPath: pagination.next_cursor_path || '',
    lowerBoundParam: incremental.lower_bound_param || '',
    upperBoundParam: incremental.upper_bound_param || '',
    headersJson: stringify(spec.headers, '{}'),
    queryJson: stringify(spec.query, '{}'),
    bodyJson: stringify(spec.body, '{}'),
    discoveryPath: discovery.path || discovery.resource_path || '',
    discoveryMethod: discovery.method || 'GET',
    discoveryRecordPath: discovery.record_path || '',
    discoveryIdField: discovery.id_field || discovery.id_path || 'id',
    discoveryNameField: discovery.name_field || discovery.name_path || 'name',
    discoveryTypeField: discovery.type_field || discovery.type_path || '',
    discoveryJson: stringify(spec.discovery),
    schemaPath: schema.path || schema.resource_path || '',
    schemaMethod: schema.method || 'GET',
    schemaRecordPath: schema.record_path || '',
    schemaIdField: schema.id_field || schema.id_path || 'id',
    schemaSourceKeyField: schema.source_key_field || schema.source_key_path || '',
    schemaIdentityField: schema.identity_field || '',
    schemaNameField: schema.name_field || schema.name_path || 'name',
    schemaTypeField: schema.type_field || schema.type_path || 'type',
    schemaNullableField: schema.nullable_field || schema.nullable_path || '',
    schemaJson: stringify(spec.schema),
    authFields: (definition.form_schema?.fields || []).map((field, index) => ({
      id: `${field.key || 'field'}-${index}`,
      key: field.key || '',
      label: field.label || field.key || '',
      control: field.control || 'password',
      binding: field.binding || '',
      required: Boolean(field.required),
      secret: Boolean(field.secret || field.write_only),
      value: '',
      hasValue: Boolean(field.has_value),
    })),
  })
}

watch(() => [props.open, props.definition], ([open]) => {
  if (open) hydrate(props.definition || {})
}, { immediate: true })

function addAuthField() {
  form.authFields.push({
    id: `field-${Date.now()}-${form.authFields.length}`,
    key: '',
    label: '',
    control: 'password',
    binding: '',
    required: true,
    secret: true,
    value: '',
    hasValue: false,
  })
}

function addAuthFieldPreset(presetKey) {
  const preset = authFieldPresets[presetKey]
  if (!preset) return
  const exists = form.authFields.some(field => String(field.key || '').toLowerCase() === preset.key)
  if (exists) {
    message.info(t('认证参数“{0}”已存在，可直接编辑', [preset.key]))
    return
  }
  form.authFields.push({
    id: `field-${Date.now()}-${form.authFields.length}`,
    ...preset,
    value: '',
    hasValue: false,
  })
}

function removeAuthField(index) {
  form.authFields.splice(index, 1)
}

function buildPayload() {
  const pagination = {
    mode: form.paginationMode,
    page_param: form.pageParam,
    page_size_param: form.pageSizeParam,
    offset_param: form.offsetParam,
    cursor_param: form.cursorParam,
    total_path: form.totalPath,
    next_cursor_path: form.nextCursorPath,
  }
  const incremental = {
    lower_bound_param: form.lowerBoundParam,
    upper_bound_param: form.upperBoundParam,
  }
  const runtimeSpec = {
    base_url: String(form.baseUrl || '').trim(),
    allow_insecure_http: Boolean(form.allowInsecureHttp),
    resource_name: String(form.resourceName || '').trim(),
    resource_path: String(form.resourcePath || '').trim(),
    method: form.method,
    record_path: String(form.recordPath || '').trim(),
    id_field: String(form.idField || 'id').trim(),
    updated_at_field: String(form.updatedAtField || '').trim(),
    source_timezone: String(form.sourceTimezone || 'Asia/Shanghai').trim(),
    headers: parseJson(form.headersJson, t('请求头')),
    query: parseJson(form.queryJson, t('查询参数')),
    body: parseJson(form.bodyJson, t('请求体')),
    pagination,
    incremental,
  }
  const discovery = parseJson(form.discoveryJson, t('资源发现扩展配置'))
  if (String(form.discoveryPath || '').trim()) {
    Object.assign(discovery, {
      path: String(form.discoveryPath).trim(),
      method: form.discoveryMethod,
      record_path: String(form.discoveryRecordPath || '').trim(),
      id_field: String(form.discoveryIdField || 'id').trim(),
      name_field: String(form.discoveryNameField || 'name').trim(),
      ...(String(form.discoveryTypeField || '').trim()
        ? { type_field: String(form.discoveryTypeField).trim() }
        : {}),
    })
  }
  if (Object.keys(discovery).length) runtimeSpec.discovery = discovery
  const schema = parseJson(form.schemaJson, t('Schema 扩展配置'))
  if (String(form.schemaPath || '').trim()) {
    Object.assign(schema, {
      path: String(form.schemaPath).trim(),
      method: form.schemaMethod,
      record_path: String(form.schemaRecordPath || '').trim(),
      id_field: String(form.schemaIdField || 'id').trim(),
      // 只有用户显式填了才写进 spec：留空即沿用旧口径（source_key 回退字段 ID）
      ...(String(form.schemaSourceKeyField || '').trim()
        ? { source_key_field: String(form.schemaSourceKeyField).trim() }
        : {}),
      ...(String(form.schemaIdentityField || '').trim()
        ? { identity_field: String(form.schemaIdentityField).trim() }
        : {}),
      name_field: String(form.schemaNameField || 'name').trim(),
      type_field: String(form.schemaTypeField || 'type').trim(),
      ...(String(form.schemaNullableField || '').trim()
        ? { nullable_field: String(form.schemaNullableField).trim() }
        : {}),
    })
  }
  if (Object.keys(schema).length) runtimeSpec.schema = schema
  return {
    project_id: Number(props.projectId),
    ...(form.providerKey ? { provider_key: String(form.providerKey).trim().toLowerCase() } : {}),
    label: String(form.label || '').trim(),
    protocol: 'rest_json',
    form_schema: {
      fields: form.authFields.map(field => ({
        key: String(field.key || '').trim(),
        label: String(field.label || field.key || '').trim(),
        control: field.control || 'text',
        required: Boolean(field.required),
        secret: Boolean(field.secret),
        write_only: Boolean(field.secret),
        ...(String(field.binding || '').trim() ? { binding: String(field.binding).trim() } : {}),
      })),
    },
    secret_values: Object.fromEntries(form.authFields
      .filter(field => field.secret && String(field.value || '').trim())
      .map(field => [String(field.key || '').trim(), field.value])),
    runtime_spec: runtimeSpec,
    capabilities: [
      'test', 'discover', 'schema', 'preview', 'snapshot_read',
      ...(form.updatedAtField ? ['incremental_read'] : []),
    ],
  }
}

function validateAuthFields() {
  for (const field of form.authFields) {
    const key = String(field.key || '').trim()
    if (!key) continue
    if (field.secret && !String(field.binding || '').trim()) {
      message.warning(t('密钥参数“{0}”需要配置绑定路径，例如 headers.Authorization', [field.label || key]))
      return false
    }
    if (field.secret && !/^(headers|query|body|auth)\./.test(String(field.binding || '').trim())) {
      message.warning(t('密钥参数“{0}”的绑定路径必须以 headers、query 或 body 开头', [field.label || key]))
      return false
    }
  }
  return true
}

async function submit() {
  if (!form.label || !form.baseUrl || !form.resourcePath) {
    message.warning(t('请填写提供方名称、API 根地址和请求路径'))
    activeTab.value = !form.label ? 'basic' : 'request'
    return
  }
  if (!validateAuthFields()) {
    activeTab.value = 'auth'
    return
  }
  if (!String(form.providerKey || '').trim() && !isEdit.value) {
    generateProviderKey()
  }
  saving.value = true
  try {
    const payload = buildPayload()
    const id = props.definition?.id || props.definition?.provider_definition_id
    const response = id
      ? await api.dataAccess.updateApiProviderDefinition(id, payload)
      : await api.dataAccess.createApiProviderDefinition(payload)
    const saved = response?.data || response || {}
    emit('saved', saved)
    emit('update:open', false)
    message.success(t('接口提供方配置已保存'))
  } catch (error) {
    message.error(error?.response?.data?.detail || error?.message || t('接口提供方保存失败'))
  } finally {
    saving.value = false
  }
}
</script>

<style scoped>
.api-provider-intro { margin-bottom: 10px; }
.api-provider-tabs :deep(.ant-tabs-nav) { margin-bottom: 12px; }
.pane-hint {
  margin: 2px 0 12px;
  padding: 8px 12px;
  border-radius: 6px;
  background: #f8fafc;
  color: #64748b;
  font-size: 12px;
  line-height: 1.7;
}
.api-provider-form { max-height: 68vh; overflow-y: auto; padding: 2px 4px 4px 0; }
.api-provider-grid { display: grid; grid-template-columns: repeat(12, minmax(0, 1fr)); gap: 0 12px; align-items: start; grid-auto-flow: row; }
.api-provider-grid :deep(.ant-form-item) { min-width: 0; margin-bottom: 10px; align-self: start; }
.api-provider-grid :deep(.ant-form-item-label) { min-height: 22px; padding-bottom: 4px; }
.api-provider-grid :deep(.ant-form-item-control),
.api-provider-grid :deep(.ant-form-item-control-input),
.api-provider-grid :deep(.ant-form-item-control-input-content) { min-width: 0; width: 100%; }
.api-provider-grid :deep(.ant-select) { width: 100%; }
.api-provider-select-field :deep(.ant-select-selector),
.api-provider-input-field :deep(.ant-input) { width: 100%; min-height: 34px; }
.api-provider-grid :deep(.ant-form-item .ant-form-item-extra) { min-height: 0; }
.field-span-3 { grid-column: span 3; }
.field-span-4 { grid-column: span 4; }
.field-span-5 { grid-column: span 5; }
.field-span-6 { grid-column: span 6; }
.field-span-7 { grid-column: span 7; }
.field-span-8 { grid-column: span 8; }
.field-span-12 { grid-column: 1 / -1; }
.field-compact { margin-bottom: 2px; }
.field-help { margin-top: 4px; color: #94a3b8; font-size: 12px; line-height: 1.6; }
.auth-presets { display: flex; flex-wrap: wrap; align-items: center; gap: 8px; margin-bottom: 10px; }
.auth-presets-label { color: #64748b; font-size: 12px; }
.auth-empty {
  padding: 18px;
  border: 1px dashed #cbd5e1;
  border-radius: 6px;
  background: #f8fafc;
  color: #64748b;
  font-size: 12px;
  text-align: center;
}
.auth-list { display: grid; gap: 8px; }
.auth-row { display: grid; grid-template-columns: 1fr 1fr 100px 1.35fr 1.35fr 78px 78px 34px; align-items: center; gap: 7px; }
.auth-row :deep(.ant-input), .auth-row :deep(.ant-select-selector) { min-height: 34px; }
.api-provider-collapse { margin-bottom: 12px; }
.api-provider-collapse :deep(.ant-collapse-header) { padding-left: 12px; }
@media (max-width: 820px) {
  .api-provider-grid { grid-template-columns: 1fr; }
  .field-span-3, .field-span-4, .field-span-5, .field-span-6, .field-span-7, .field-span-8, .field-span-12 { grid-column: 1 / -1; }
  .auth-row { grid-template-columns: 1fr 1fr; }
}
</style>

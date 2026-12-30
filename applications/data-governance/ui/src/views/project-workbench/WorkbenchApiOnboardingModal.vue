<template>
  <a-modal
    :open="open"
    :title="$t('AI 自动配置 API 数据来源')"
    width="760px"
    :confirm-loading="loading"
    :ok-text="$t('交给 AI 探索')"
    :cancel-text="$t('取消')"
    @update:open="$emit('update:open', $event)"
    @ok="submit"
  >
    <div class="api-onboarding-intro">
      <strong>{{ $t('只需要提供入口信息，AI 会读取文档、探测只读接口并生成配置草稿。') }}</strong>
      <span>{{ $t('密码、Token 和 AppKey 直接加密保存，不会进入 AI 对话。') }}</span>
    </div>
    <a-form layout="vertical" class="api-onboarding-form">
      <div class="api-onboarding-grid">
        <a-form-item :label="$t('数据来源名称')" required>
          <a-input v-model:value="form.datasourceName" :placeholder="$t('例如：明道客户数据')" />
        </a-form-item>
        <a-form-item :label="$t('接口地址')" required>
          <a-input v-model:value="form.baseUrl" placeholder="https://api.example.com" />
        </a-form-item>
        <a-form-item :label="$t('接口文档名称')">
          <a-input v-model:value="form.sourceName" :placeholder="$t('例如：客户接口 OpenAPI')" />
        </a-form-item>
        <a-form-item :label="$t('文档地址（可选）')">
          <a-input v-model:value="form.documentUrl" :placeholder="$t('仅作为线索，AI 不会绕过安全策略主动抓取任意地址')" />
        </a-form-item>
      </div>

      <a-form-item :label="$t('上传接口文档（PDF / Word / Markdown，可选）')">
        <div class="api-onboarding-doc-file">
          <a-upload
            :show-upload-list="false"
            accept=".pdf,.docx,.doc,.md,.markdown,.txt,.json,.yaml,.yml"
            :before-upload="handleDocumentFile"
          >
            <a-button :loading="documentFileParsing">
              <UploadOutlined /> {{ $t('选择文件') }} </a-button>
          </a-upload>
          <span
            v-if="form.documentFile"
            class="api-onboarding-doc-file__name"
          >
            {{ form.documentFile }}
            <a-tag
              v-if="form.contract"
              color="green"
            > {{ $t('已解析 \u007b0\u007d 个候选操作', [form.contract.operation_count || 0]) }} </a-tag>
          </span>
        </div>
        <div class="api-onboarding-doc-file__hint"> {{ $t('上传 PDF / Word / Markdown 等接口文档，系统会提取文本并解析候选接口；解析结果随草稿交给 AI 对话继续配置。') }} </div>
      </a-form-item>

      <a-form-item :label="$t('粘贴接口文档（OpenAPI / Swagger JSON 或 YAML，可选）')">
        <a-textarea
          v-model:value="form.documentContent"
          :auto-size="{ minRows: 5, maxRows: 12 }"
          :placeholder="$t('把接口文档粘贴到这里；也可以上传文件或直接在 AI 对话中上传文档。')"
        />
      </a-form-item>

      <a-divider orientation="left">{{ $t('认证信息') }}</a-divider>
      <a-form-item :label="$t('认证方式')">
        <a-select v-model:value="form.authType" :options="authOptions" />
      </a-form-item>
      <div v-if="form.authType === 'bearer'" class="api-onboarding-grid">
        <a-form-item class="field-span-12" :label="$t('Authorization 值')" required>
          <a-input-password v-model:value="form.token" :placeholder="$t('例如：Bearer eyJ...')" />
        </a-form-item>
      </div>
      <div v-else-if="form.authType === 'api_key'" class="api-onboarding-grid">
        <a-form-item class="field-span-12" :label="$t('落点')" required>
          <a-radio-group
            v-model:value="form.apiKeyLocation"
            option-type="button"
            :options="[
              { label: $t('请求头 Header'), value: 'header' },
              { label: $t('URL 查询参数 Query'), value: 'query' },
            ]"
          />
        </a-form-item>
        <a-form-item :label="form.apiKeyLocation === 'query' ? $t('参数名称') : $t('请求头名称')" required>
          <a-input v-model:value="form.apiKeyName" :placeholder="form.apiKeyLocation === 'query' ? $t('例如：key 或 app_key') : $t('例如：HAP-Appkey 或 X-API-Key')" />
        </a-form-item>
        <a-form-item :label="form.apiKeyLocation === 'query' ? $t('参数值') : $t('请求头值')" required>
          <a-input-password v-model:value="form.apiKeyValue" />
        </a-form-item>
      </div>
      <div v-else-if="form.authType === 'signature'" class="api-onboarding-grid">
        <a-form-item :label="$t('签名模式')" required>
          <a-select
            v-model:value="form.signMode"
            :options="[
              { label: $t('HMAC（带密钥）'), value: 'hmac' },
              { label: $t('纯摘要（无密钥，如 MD5）'), value: 'digest' },
              { label: $t('静态签名（AppKey + 预计算 Sign 静态请求头）'), value: 'static' },
            ]"
          />
        </a-form-item>
        <template v-if="form.signMode !== 'static'">
          <a-form-item :label="$t('算法')" required>
            <a-select v-model:value="form.signAlgorithm" show-search :options="hashAlgorithmOptions" :placeholder="$t('例如 sha256')" />
          </a-form-item>
          <a-form-item
            v-if="form.signMode === 'hmac'"
            class="field-span-12"
            :label="$t('签名密钥（Secret）')"
            required
          >
            <a-input-password v-model:value="form.signSecret" :placeholder="$t('例如 AppSecret；签名规范化串与输出落点由 AI 根据文档生成')" />
          </a-form-item>
          <a-form-item :label="$t('AppKey / 静态键值（可选）')">
            <a-input v-model:value="form.signAppKey" :placeholder="$t('例如 HAP-Appkey 的值')" />
          </a-form-item>
          <a-form-item :label="$t('静态键请求头名（可选）')">
            <a-input v-model:value="form.signAppKeyHeader" :placeholder="$t('例如 HAP-Appkey')" />
          </a-form-item>
        </template>
        <template v-else>
          <a-form-item :label="$t('AppKey 请求头名')" required>
            <a-input v-model:value="form.signAppKeyHeader" :placeholder="$t('例如 HAP-Appkey')" />
          </a-form-item>
          <a-form-item :label="$t('AppKey 值')" required>
            <a-input v-model:value="form.signAppKey" :placeholder="$t('服务商提供的 AppKey')" />
          </a-form-item>
          <a-form-item :label="$t('Sign 请求头名')" required>
            <a-input v-model:value="form.signSignHeader" :placeholder="$t('例如 HAP-Sign')" />
          </a-form-item>
          <a-form-item :label="$t('Sign 值（预计算签名）')" required>
            <a-input-password v-model:value="form.signSign" :placeholder="$t('服务商预计算的签名，原样放入请求头')" />
          </a-form-item>
        </template>
        <a-alert
          class="field-span-12"
          type="info"
          show-icon
          :message="form.signMode === 'static'
            ? $t('静态签名将 AppKey 与预计算 Sign 作为静态请求头原样携带，运行时不重新计算签名；适合明道、泛微、钉钉等提供固定 AppKey+Sign 的开放平台。')
            : $t('签名规范化串（canonical）、输出落点与编码由 AI 根据接口文档自动生成，这里只需提供密钥。')"
        />
      </div>
      <div v-else-if="form.authType === 'basic'" class="api-onboarding-grid">
        <a-form-item :label="$t('用户名')" required>
          <a-input v-model:value="form.username" />
        </a-form-item>
        <a-form-item :label="$t('密码')" required>
          <a-input-password v-model:value="form.password" />
        </a-form-item>
      </div>
      <div v-else-if="form.authType === 'oauth2_client_credentials'" class="api-onboarding-grid">
        <a-form-item class="field-span-12" :label="$t('Token 地址')" required>
          <a-input v-model:value="form.oauthTokenUrl" placeholder="https://api.example.com/oauth/token" />
        </a-form-item>
        <a-form-item label="Client ID" required>
          <a-input v-model:value="form.oauthClientId" />
        </a-form-item>
        <a-form-item label="Client Secret" required>
          <a-input-password v-model:value="form.oauthClientSecret" />
        </a-form-item>
        <a-form-item class="field-span-12" label="Scope">
          <a-input v-model:value="form.oauthScope" :placeholder="$t('可选，例如 data.read')" />
        </a-form-item>
      </div>
      <div v-else-if="form.authType === 'oauth2_authorization_code'" class="api-onboarding-grid">
        <a-form-item class="field-span-12" :label="$t('授权地址')" required>
          <a-input v-model:value="form.oauthAuthorizeUrl" placeholder="https://auth.example.com/oauth/authorize" />
        </a-form-item>
        <a-form-item class="field-span-12" :label="$t('Token 地址')" required>
          <a-input v-model:value="form.oauthTokenUrl" placeholder="https://auth.example.com/oauth/token" />
        </a-form-item>
        <a-form-item label="Client ID" required>
          <a-input v-model:value="form.oauthClientId" />
        </a-form-item>
        <a-form-item label="Client Secret" required>
          <a-input-password v-model:value="form.oauthClientSecret" />
        </a-form-item>
        <a-form-item class="field-span-12" :label="$t('回调地址')" required>
          <a-input v-model:value="form.oauthRedirectUri" :placeholder="$t('系统部署后的 OAuth 回调地址')" />
        </a-form-item>
        <a-form-item class="field-span-12" label="Scope">
          <a-input v-model:value="form.oauthScope" :placeholder="$t('可选，例如 data.read offline_access')" />
        </a-form-item>
      </div>
      <a-alert
        v-if="form.authType === 'basic'"
        type="info"
        show-icon
        :message="$t('AI 会根据接口文档判断 Basic Auth 是否需要特殊编码；当前输入仅作为安全凭据保存。')"
      />
    </a-form>

    <div class="api-onboarding-direct">
      <span class="api-onboarding-direct__hint">{{ $t('不想填表单？') }}</span>
      <a-button
        type="link"
        class="api-onboarding-direct__link"
        @click="goDirectChat"
      > {{ $t('直接在 AI 对话里配置（可上传文档或粘贴网址）') }} </a-button>
    </div>
  </a-modal>
</template>

<script setup>
import { onBeforeUnmount, onMounted, reactive, ref } from 'vue'
import { message } from 'ant-design-vue'
import { UploadOutlined } from '@ant-design/icons-vue'
import api from '@/api'
import { t } from '@/i18n'

const props = defineProps({
  open: { type: Boolean, default: false },
  projectId: { type: [Number, String], default: null },
})

const emit = defineEmits(['update:open', 'started', 'direct-chat'])

function goDirectChat() {
  emit('update:open', false)
  emit('direct-chat', { projectId: Number(props.projectId) })
}
const loading = ref(false)
const documentFileParsing = ref(false)
let pendingOAuth = null
const authOptions = [
  { label: t('无认证 / 文档中定义'), value: 'none' },
  { label: 'Bearer Token', value: 'bearer' },
  { label: 'API Key / AppKey', value: 'api_key' },
  { label: t('签名认证（HMAC / MD5 等）'), value: 'signature' },
  { label: t('用户名 + 密码'), value: 'basic' },
  { label: 'OAuth2 Client Credentials', value: 'oauth2_client_credentials' },
  { label: t('OAuth2 浏览器授权'), value: 'oauth2_authorization_code' },
]
const hashAlgorithmOptions = [
  { label: 'MD5', value: 'md5' },
  { label: 'SHA-1', value: 'sha1' },
  { label: 'SHA-224', value: 'sha224' },
  { label: 'SHA-256', value: 'sha256' },
  { label: 'SHA-384', value: 'sha384' },
  { label: 'SHA-512', value: 'sha512' },
  { label: 'SHA3-256', value: 'sha3_256' },
  { label: 'SHA3-512', value: 'sha3_512' },
]
const form = reactive(createForm())

function handleOAuthMessage(event) {
  const data = event?.data
  if (!pendingOAuth || !data || data.type !== 'api-source-oauth') return
  if (event.source !== pendingOAuth.popup) return
  if (pendingOAuth.state && String(data.state || '') !== pendingOAuth.state) return
  const detail = { ...data, draft_id: pendingOAuth.draftId }
  pendingOAuth = null
  window.dispatchEvent(new CustomEvent('api-source-oauth-complete', { detail }))
  if (data.status === 'error') message.error(t('OAuth 授权未完成，请检查授权配置后重试'))
}

onMounted(() => window.addEventListener('message', handleOAuthMessage))
onBeforeUnmount(() => window.removeEventListener('message', handleOAuthMessage))

function createForm() {
  return {
    datasourceName: '',
    baseUrl: '',
    sourceName: '',
    documentUrl: '',
    documentContent: '',
    documentFile: '',
    documentFileObject: null,
    contract: null,
    authType: 'none',
    token: '',
    apiKeyLocation: 'header',
    apiKeyName: '',
    apiKeyValue: '',
    signMode: 'hmac',
    signAlgorithm: 'sha256',
    signSecret: '',
    signAppKey: '',
    signAppKeyHeader: '',
    signSign: '',
    signSignHeader: '',
    username: '',
    password: '',
    oauthTokenUrl: '',
    oauthAuthorizeUrl: '',
    oauthClientId: '',
    oauthClientSecret: '',
    oauthScope: '',
    oauthRedirectUri: '',
  }
}

function credentialsPayload() {
  if (form.authType === 'bearer') return { token: form.token }
  if (form.authType === 'api_key') return { api_key: form.apiKeyValue }
  if (form.authType === 'signature') {
    const payload = {}
    if (form.signMode === 'hmac') payload.sign_secret = form.signSecret
    if (form.signMode === 'static') {
      if (form.signAppKey) payload.sign_app_key = form.signAppKey
      if (form.signSign) payload.sign_sign = form.signSign
      return payload
    }
    if (form.signAppKey) payload.sign_app_key = form.signAppKey
    return payload
  }
  if (form.authType === 'basic') return { username: form.username, password: form.password }
  if (form.authType === 'oauth2_client_credentials') return {
    client_id: form.oauthClientId,
    client_secret: form.oauthClientSecret,
  }
  if (form.authType === 'oauth2_authorization_code') return { client_secret: form.oauthClientSecret }
  return {}
}

function formSchema() {
  if (form.authType === 'bearer') return [{ key: 'token', label: 'Authorization', control: 'password', secret: true, write_only: true, required: true, binding: 'headers.Authorization' }]
  if (form.authType === 'api_key') {
    const name = form.apiKeyName || 'X-API-Key'
    const location = form.apiKeyLocation === 'query' ? 'query' : 'headers'
    return [{ key: 'api_key', label: name, control: 'password', secret: true, write_only: true, required: true, binding: `${location}.${name}` }]
  }
  if (form.authType === 'signature') {
    const fields = []
    if (form.signMode === 'hmac') {
      fields.push({ key: 'sign_secret', label: t('签名密钥'), control: 'password', secret: true, write_only: true, required: true, binding: 'auth.secret' })
    }
    if (form.signMode === 'static') {
      const appKeyHeader = (form.signAppKeyHeader || 'X-App-Key').trim()
      const signHeader = (form.signSignHeader || 'X-Sign').trim()
      fields.push({ key: 'sign_app_key', label: appKeyHeader, control: 'text', secret: true, write_only: true, required: true, binding: `headers.${appKeyHeader}` })
      fields.push({ key: 'sign_sign', label: signHeader, control: 'password', secret: true, write_only: true, required: true, binding: `headers.${signHeader}` })
      return fields
    }
    if (form.signAppKey && form.signAppKeyHeader) {
      fields.push({ key: 'sign_app_key', label: form.signAppKeyHeader, control: 'text', secret: true, write_only: true, required: false, binding: `headers.${form.signAppKeyHeader}` })
    }
    return fields
  }
  if (form.authType === 'basic') return [
    { key: 'username', label: t('用户名'), control: 'text', secret: true, write_only: true, required: true, binding: 'auth.username' },
    { key: 'password', label: t('密码'), control: 'password', secret: true, write_only: true, required: true, binding: 'auth.password' },
  ]
  if (form.authType === 'oauth2_client_credentials') return [
    { key: 'client_id', label: 'Client ID', control: 'text', secret: true, write_only: true, required: true, binding: 'auth.client_id' },
    { key: 'client_secret', label: 'Client Secret', control: 'password', secret: true, write_only: true, required: true, binding: 'auth.client_secret' },
  ]
  if (form.authType === 'oauth2_authorization_code') return [
    { key: 'client_secret', label: 'Client Secret', control: 'password', secret: true, write_only: true, required: true, binding: 'auth.client_secret' },
  ]
  return []
}

async function handleDocumentFile(file) {
  // 阻止 a-upload 默认上传，改走受控解析接口（后端提取 PDF/Word/Markdown 文本并解析候选）。
  documentFileParsing.value = true
  try {
    const response = await api.dataAccess.parseApiContractFile(props.projectId, file)
    const contract = response?.data || response || {}
    form.documentFile = file?.name || ''
    form.contract = contract
    message.success(t('已解析接口文档，发现 {0} 个候选操作', [contract?.operation_count || 0]))
  } catch (error) {
    form.documentFile = ''
    form.contract = null
    message.error(error?.response?.data?.detail || error?.message || t('接口文档解析失败'))
  } finally {
    documentFileParsing.value = false
  }
  // 同时把文件上传到工作区拿到 file_id，供 AI 对话里显示为可点击的附件条目；
  // 上传失败不阻断解析，附件仅作展示。
  try {
    const uploadResp = await api.files.upload(props.projectId, file, {
      module: 'data_access',
      entity_type: 'document',
    })
    const data = uploadResp?.data || uploadResp || {}
    if (data?.file_id) {
      form.documentFileObject = {
        file_id: data.file_id,
        file_name: data.file_name || file?.name || '',
        file_type: data.file_type || file?.type || '',
        file_path: data.file_path || null,
        file_size: data.file_size || file?.size || null,
        download_url: data.download_url || `/api/v1/files/${data.file_id}/download`,
      }
    }
  } catch (error) {
    console.warn(t('接口文档附件上传失败（仅影响展示）：'), error)
  }
  return false
}

async function submit() {
  if (!String(form.datasourceName || '').trim() || !String(form.baseUrl || '').trim()) {
    message.warning(t('请填写数据来源名称和接口地址'))
    return
  }
  if (form.authType === 'api_key' && (!form.apiKeyName || !form.apiKeyValue)) {
    message.warning(t('请填写 API Key 请求头名称和值'))
    return
  }
  if (form.authType === 'bearer' && !form.token) {
    message.warning(t('请填写 Bearer Token'))
    return
  }
  if (form.authType === 'signature' && form.signMode === 'hmac' && !form.signSecret) {
    message.warning(t('请填写签名密钥'))
    return
  }
  if (form.authType === 'signature' && form.signMode === 'static' && (!form.signAppKey || !form.signAppKeyHeader || !form.signSign || !form.signSignHeader)) {
    message.warning(t('请填写 AppKey 请求头名、AppKey 值、Sign 请求头名和预计算 Sign 值'))
    return
  }
  if (form.authType === 'basic' && (!form.username || !form.password)) {
    message.warning(t('请填写用户名和密码'))
    return
  }
  if (form.authType === 'oauth2_client_credentials' && (!form.oauthTokenUrl || !form.oauthClientId || !form.oauthClientSecret)) {
    message.warning(t('请填写 OAuth2 Token 地址、Client ID 和 Client Secret'))
    return
  }
  if (form.authType === 'oauth2_authorization_code' && (!form.oauthAuthorizeUrl || !form.oauthTokenUrl || !form.oauthClientId || !form.oauthClientSecret || !form.oauthRedirectUri)) {
    message.warning(t('请填写 OAuth2 授权地址、Token 地址、Client ID、Client Secret 和回调地址'))
    return
  }
  loading.value = true
  try {
    const draftResponse = await api.dataAccess.createApiSourceOnboardingDraft({
      project_id: Number(props.projectId),
      label: form.datasourceName.trim(),
      candidate_spec: {
        form_schema: { fields: formSchema() },
        runtime_spec: {
          base_url: form.baseUrl.trim(),
          method: 'GET',
          headers: { Accept: 'application/json' },
          ...(form.authType === 'signature' ? {
            auth: form.signMode === 'static' ? {
              type: 'signature',
              mode: 'static',
            } : {
              type: 'signature',
              mode: form.signMode,
              algorithm: form.signAlgorithm,
              ...(form.signMode === 'hmac' ? { secret: '{{sign_secret}}' } : {}),
            },
            ...(form.signMode === 'static' ? {
              headers: {
                Accept: 'application/json',
                [form.signAppKeyHeader]: '{{sign_app_key}}',
                [form.signSignHeader]: '{{sign_sign}}',
              },
            } : {}),
          } : form.authType === 'basic' ? {
            auth: { type: 'basic', username: '{{username}}', password: '{{password}}' },
          } : form.authType === 'oauth2_client_credentials' ? {
            auth: {
              type: 'oauth2_client_credentials',
              token_path: form.oauthTokenUrl.trim(),
              client_id: '{{client_id}}',
              client_secret: '{{client_secret}}',
              ...(form.oauthScope.trim() ? { scope: form.oauthScope.trim() } : {}),
            },
          } : form.authType === 'oauth2_authorization_code' ? {
            auth: {
              type: 'oauth2_authorization_code',
              token_path: form.oauthTokenUrl.trim(),
              client_id: form.oauthClientId.trim(),
            },
          } : {}),
        },
      },
      source_materials: {
        source_name: form.sourceName.trim(),
        document_url: form.documentUrl.trim(),
        content: form.documentContent,
        ...(form.documentFile ? { document_file: form.documentFile.trim() } : {}),
        ...(form.contract ? { contract: form.contract } : {}),
      },
    })
    const draft = draftResponse?.data || draftResponse || {}
    if (!draft.draft_id) throw new Error(t('API 接入草稿创建失败'))
    if (String(form.documentUrl || '').trim()) {
      const contractResponse = await api.dataAccess.fetchApiContractUrl({
        project_id: Number(props.projectId),
        url: form.documentUrl.trim(),
      })
      const contract = contractResponse?.data || contractResponse || {}
      await api.dataAccess.updateApiSourceOnboardingDraft(draft.draft_id, {
        project_id: Number(props.projectId),
        source_materials: {
          source_name: form.sourceName.trim(),
          document_url: form.documentUrl.trim(),
          content: form.documentContent,
          ...(form.documentFile ? { document_file: form.documentFile.trim() } : {}),
          ...(contract ? { contract } : {}),
        },
      })
    }
    const credentials = credentialsPayload()
    if (Object.keys(credentials).length) {
      await api.dataAccess.saveApiSourceOnboardingCredentials(draft.draft_id, {
        project_id: Number(props.projectId),
        values: credentials,
      })
    }
    if (form.authType === 'oauth2_authorization_code') {
      const pkce = await createPkcePair()
      const oauthResponse = await api.dataAccess.startApiSourceOAuth(draft.draft_id, {
        project_id: Number(props.projectId),
        authorize_url: form.oauthAuthorizeUrl.trim(),
        token_url: form.oauthTokenUrl.trim(),
        client_id: form.oauthClientId.trim(),
        scope: form.oauthScope.trim(),
        redirect_uri: form.oauthRedirectUri.trim(),
        code_challenge: pkce.challenge,
        code_challenge_method: 'S256',
        code_verifier: pkce.verifier,
      })
          const authorizationUrl = oauthResponse?.data?.authorization_url || oauthResponse?.authorization_url
          if (authorizationUrl) {
            const parsed = new URL(authorizationUrl, window.location.origin)
            const popup = window.open(authorizationUrl, '_blank', 'popup,width=520,height=720')
            if (!popup) {
              message.warning(t('浏览器阻止了 OAuth 授权窗口，请允许弹窗后重试'))
            } else {
              pendingOAuth = {
                draftId: draft.draft_id,
                state: parsed.searchParams.get('state') || '',
                popup,
              }
            }
          }
    }
    emit('started', {
      draft,
      projectId: Number(props.projectId),
      datasourceName: form.datasourceName.trim(),
      documentContent: form.documentContent,
      documentFile: form.documentFile,
      documentFileObject: form.documentFileObject,
      contract: form.contract,
      sourceName: form.sourceName.trim(),
      documentUrl: form.documentUrl.trim(),
    })
    Object.assign(form, createForm())
    emit('update:open', false)
    message.success(t('已创建 API 接入草稿，AI 将开始探索'))
  } catch (error) {
    message.error(error?.response?.data?.detail || error?.message || t('API 接入草稿创建失败'))
  } finally {
    loading.value = false
  }
}

async function createPkcePair() {
  const bytes = new Uint8Array(32)
  crypto.getRandomValues(bytes)
  const toBase64Url = value => btoa(String.fromCharCode(...value))
    .replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/g, '')
  const verifier = toBase64Url(bytes)
  const digest = await crypto.subtle.digest('SHA-256', new TextEncoder().encode(verifier))
  return { verifier, challenge: toBase64Url(new Uint8Array(digest)) }
}
</script>

<style scoped>
.api-onboarding-intro { display: grid; gap: 4px; margin-bottom: 16px; padding: 12px 14px; border: 1px solid #dbeafe; border-radius: 8px; background: #f8fbff; color: #475569; }
.api-onboarding-intro strong { color: #1e3a8a; font-size: 14px; }
.api-onboarding-intro span { font-size: 12px; }
.api-onboarding-form { max-height: 62vh; overflow-y: auto; padding-right: 6px; }
.api-onboarding-grid { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 0 14px; }
.api-onboarding-grid :deep(.ant-form-item) { min-width: 0; }
.field-span-12 { grid-column: 1 / -1; }
.api-onboarding-doc-file { display: flex; align-items: center; gap: 10px; flex-wrap: wrap; }
.api-onboarding-doc-file__name { display: inline-flex; align-items: center; gap: 8px; min-width: 0; color: #475569; font-size: 12px; }
.api-onboarding-doc-file__hint { margin-top: 4px; color: #94a3b8; font-size: 12px; }
.api-onboarding-direct { display: flex; align-items: center; justify-content: center; gap: 6px; margin-top: 14px; padding-top: 12px; border-top: 1px dashed #e2e8f0; }
.api-onboarding-direct__hint { color: #94a3b8; font-size: 12px; }
.api-onboarding-direct__link { padding: 0; height: auto; font-size: 12px; }
@media (max-width: 700px) { .api-onboarding-grid { grid-template-columns: 1fr; } .field-span-12 { grid-column: auto; } }
</style>

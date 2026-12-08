<script setup>
// 系统设置 → 集成密钥：签发/复制/吊销「本体管理器集成密钥」（读写/只读）。
// 密钥 secret 只在创建时返回一次，需立即复制到插件（或第三方系统）。
import { computed, onMounted, reactive, ref } from 'vue'
import { message, Modal } from 'ant-design-vue'
import {
  CopyOutlined,
  KeyOutlined,
  PlusOutlined,
  ReloadOutlined,
  StopOutlined,
} from '@ant-design/icons-vue'
import api from '@/api'
import { t } from '@/i18n'

const loading = ref(false)
const integrations = ref([])
const projects = ref([])

// 新建集成弹窗
const createVisible = ref(false)
const createLoading = ref(false)
const createForm = reactive({ project_ids: [], name: '', mode: 'readwrite' })

// 密钥回显弹窗（仅创建时一次）
const keyModalVisible = ref(false)
const keyResult = ref(null)

async function loadProjects() {
  try {
    const res = await api.projects.list({ page_size: 500 })
    const data = res?.data ?? res
    projects.value = Array.isArray(data) ? data : (data?.items || [])
  } catch {
    projects.value = []
  }
}

async function loadIntegrations() {
  loading.value = true
  try {
    integrations.value = await api.platform.listOntologyIntegrations()
  } catch (error) {
    message.error(error?.message || t('读取集成密钥失败'))
    integrations.value = []
  } finally {
    loading.value = false
  }
}

function openCreate() {
  createForm.project_ids = []
  createForm.name = ''
  createForm.mode = 'readwrite'
  createVisible.value = true
}

async function submitCreate() {
  if (!createForm.project_ids.length) {
    message.warning(t('请至少选择一个项目'))
    return
  }
  if (!createForm.name.trim()) {
    message.warning(t('请填写集成名称'))
    return
  }
  createLoading.value = true
  try {
    const result = await api.platform.createOntologyIntegration({
      project_ids: createForm.project_ids,
      name: createForm.name.trim(),
      mode: createForm.mode,
    })
    createVisible.value = false
    keyResult.value = result
    keyModalVisible.value = true
    await loadIntegrations()
  } catch (error) {
    message.error(error?.message || t('创建失败'))
  } finally {
    createLoading.value = false
  }
}

async function issueKey(integration) {
  try {
    const result = await api.platform.issueOntologyIntegrationKey(integration.id, { name: '默认密钥' })
    keyResult.value = result
    keyModalVisible.value = true
    await loadIntegrations()
  } catch (error) {
    message.error(error?.message || t('续发密钥失败'))
  }
}

function revokeKey(integration, key) {
  Modal.confirm({
    title: t('吊销密钥「{0}」？', [key.name]),
    content: t('吊销后使用该密钥的插件/系统将立即无法访问，且不可恢复。'),
    okText: t('吊销'),
    okType: 'danger',
    cancelText: t('取消'),
    onOk: async () => {
      try {
        await api.platform.revokeOntologyIntegrationKey(integration.id, key.key_id)
        message.success(t('已吊销'))
        await loadIntegrations()
      } catch (error) {
        message.error(error?.message || t('吊销失败'))
      }
    },
  })
}

function revokeIntegration(integration) {
  Modal.confirm({
    title: t('吊销集成「{0}」？', [integration.name]),
    content: t('将停用该集成的全部密钥与服务账号，且不可恢复。'),
    okText: t('吊销'),
    okType: 'danger',
    cancelText: t('取消'),
    onOk: async () => {
      try {
        await api.platform.revokeOntologyIntegration(integration.id)
        message.success(t('已吊销'))
        await loadIntegrations()
      } catch (error) {
        message.error(error?.message || t('吊销失败'))
      }
    },
  })
}

function projectNames(projectIds) {
  if (!projectIds || !projectIds.length) return t('未绑定项目')
  return projectIds.map(id => {
    const p = projects.value.find(item => String(item.id) === String(id))
    return p ? p.name : t('项目 {0}', [id])
  }).join('、')
}

function modeLabel(keys) {
  return keys?.some(k => (k.scopes || []).includes('ontology.manage.write')) ? t('读写') : t('只读')
}

async function copyKey() {
  if (!keyResult.value) return
  const text = `${keyResult.value.key_id}:${keyResult.value.key_secret}`
  try {
    await navigator.clipboard.writeText(text)
    message.success(t('已复制（KeyID:Secret 格式），请粘贴到本体管理器/第三方系统的「密钥集成」配置中'))
  } catch {
    message.warning(t('复制失败，请手动选择复制'))
  }
}

onMounted(() => {
  void loadProjects()
  void loadIntegrations()
})
</script>

<template>
  <div class="integration-panel">
    <div class="integration-heading">
      <div>
        <h3>{{ $t('本体管理器集成密钥') }}</h3>
        <p>{{ $t('为独立部署或第三方系统签发访问本体数据的密钥：读写密钥可查看、编辑、发布本体；只读密钥仅可查看。') }}</p>
      </div>
      <a-button type="primary" @click="openCreate"><PlusOutlined /> {{ $t('新建集成') }}</a-button>
    </div>

    <a-spin :spinning="loading">
      <a-empty v-if="!integrations.length && !loading" :description="$t('尚未创建集成密钥')">
        <a-button type="primary" @click="openCreate"><PlusOutlined /> {{ $t('新建集成') }}</a-button>
      </a-empty>

      <div v-for="integration in integrations" :key="integration.id" class="integration-card">
        <div class="integration-card__head">
          <div>
            <strong>{{ integration.name }}</strong>
            <span class="integration-card__meta"> {{ $t('项目：\u007b0\u007d · 权限：\u007b1\u007d', [projectNames(integration.project_ids), modeLabel(integration.keys)]) }}
            </span>
          </div>
          <div class="integration-card__actions">
            <a-button size="small" :disabled="!integration.is_active" @click="issueKey(integration)"><KeyOutlined /> {{ $t('续发密钥') }}</a-button>
            <a-button size="small" danger :disabled="!integration.is_active" @click="revokeIntegration(integration)"><StopOutlined /> {{ $t('吊销') }}</a-button>
          </div>
        </div>

        <a-table
          :data-source="integration.keys"
          :pagination="false"
          row-key="key_id"
          size="small"
        >
          <a-table-column :title="$t('密钥')" data-index="key_id" key="key_id" />
          <a-table-column :title="$t('名称')" data-index="name" key="name" width="160" />
          <a-table-column :title="$t('权限')" key="mode" width="90">
            <template #default="{ record }">
              <a-tag :color="(record.scopes || []).includes('ontology.manage.write') ? 'blue' : 'default'">
                {{ (record.scopes || []).includes('ontology.manage.write') ? $t('读写') : $t('只读') }}
              </a-tag>
            </template>
          </a-table-column>
          <a-table-column :title="$t('状态')" key="status" width="90">
            <template #default="{ record }">
              <a-tag :color="record.is_active ? 'green' : 'default'">{{ record.is_active ? $t('生效') : $t('已吊销') }}</a-tag>
            </template>
          </a-table-column>
          <a-table-column :title="$t('操作')" key="actions" width="110">
            <template #default="{ record }">
              <a-button v-if="record.is_active" type="link" size="small" danger @click="revokeKey(integration, record)">{{ $t('吊销') }}</a-button>
            </template>
          </a-table-column>
        </a-table>
      </div>
    </a-spin>

    <!-- 新建集成 -->
    <a-modal v-model:open="createVisible" :title="$t('新建集成')" :confirm-loading="createLoading" @ok="submitCreate">
      <div class="create-form">
        <label><span>{{ $t('项目（可多选）') }}</span>
          <a-select v-model:value="createForm.project_ids" mode="multiple" show-search option-filter-prop="label" :placeholder="$t('选择密钥可访问的一个或多个项目')">
            <a-select-option v-for="p in projects" :key="p.id" :value="p.id" :label="p.name">{{ p.name }}</a-select-option>
          </a-select>
        </label>
        <label><span>{{ $t('集成名称') }}</span><a-input v-model:value="createForm.name" :placeholder="$t('例如：某单位本体治理系统')" /></label>
        <div class="create-form__mode">
          <span>{{ $t('权限') }}</span>
          <a-radio-group v-model:value="createForm.mode">
            <a-radio value="readwrite">{{ $t('读写（查看 + 编辑 + 发布）') }}</a-radio>
            <a-radio value="read">{{ $t('只读（仅查看）') }}</a-radio>
          </a-radio-group>
        </div>
      </div>
    </a-modal>

    <!-- 密钥回显 -->
    <a-modal v-model:open="keyModalVisible" :title="$t('请立即复制密钥')" :footer="null" width="560px">
      <div v-if="keyResult" class="key-result">
        <a-alert type="warning" show-icon :message="$t('密钥 Secret 仅显示这一次，关闭后无法再次查看。')" />
        <div class="key-result__item">
          <span>KeyID</span>
          <code>{{ keyResult.key_id }}</code>
        </div>
        <div class="key-result__item">
          <span>Secret</span>
          <code class="key-result__secret">{{ keyResult.key_secret }}</code>
        </div>
        <div class="key-result__item">
          <span>{{ $t('权限') }}</span>
          <a-tag :color="keyResult.mode === 'readwrite' ? 'blue' : 'default'">{{ keyResult.mode === 'readwrite' ? $t('读写') : $t('只读') }}</a-tag>
        </div>
        <a-button type="primary" block @click="copyKey"><CopyOutlined /> {{ $t('复制密钥（KeyID:Secret）') }}</a-button>
      </div>
    </a-modal>
  </div>
</template>

<style scoped>
.integration-panel { padding: 8px 4px; }
.integration-heading { display: flex; align-items: flex-start; justify-content: space-between; gap: 16px; margin-bottom: 20px; }
.integration-heading h3 { margin: 0 0 6px; font-size: 16px; color: #22304b; }
.integration-heading p { margin: 0; color: #7a8495; font-size: 12px; line-height: 1.6; }
.integration-card { display: grid; gap: 12px; margin-bottom: 18px; padding: 16px 18px; border: 1px solid #e3e8f0; border-radius: 10px; background: #fff; }
.integration-card__head { display: flex; align-items: center; justify-content: space-between; gap: 12px; }
.integration-card__head > div:first-child { display: grid; gap: 4px; }
.integration-card__head strong { color: #1c2840; font-size: 14px; }
.integration-card__meta { color: #7a8495; font-size: 12px; }
.integration-card__actions { display: flex; gap: 8px; }
.create-form { display: grid; gap: 14px; }
.create-form > label { display: grid; gap: 6px; }
.create-form > label > span { color: #344054; font-size: 12px; font-weight: 600; }
.create-form__mode { display: grid; gap: 8px; }
.create-form__mode > span { color: #344054; font-size: 12px; font-weight: 600; }
.key-result { display: grid; gap: 14px; }
.key-result__item { display: grid; gap: 4px; }
.key-result__item span { color: #344054; font-size: 12px; font-weight: 600; }
.key-result__item code { padding: 8px 10px; border-radius: 6px; background: #f4f7fd; color: #1c2840; font-size: 12px; word-break: break-all; }
.key-result__secret { color: #7a3b12 !important; }
</style>

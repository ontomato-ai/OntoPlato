<script setup>
import { ref, onMounted, computed } from 'vue'
import { useProjectStore } from '@/stores/project'
import { message, Modal } from 'ant-design-vue'
import SyncEmptyState from '@/components/sync/SyncEmptyState.vue'
import request from '@/utils/request'
import {
  normalizeM3NamespaceName,
  rejectM3BuiltinNamespaceCandidates,
} from '@/utils/m3BuiltinNamespace'

const projectStore = useProjectStore()
const loading = ref(false)
const namespaces = ref([])
const createVisible = ref(false)
const createSubmitting = ref(false)
const editVisible = ref(false)
const editingNs = ref(null)
const deletePreviewVisible = ref(false)
const deletePreviewLoading = ref(false)
const deletePreview = ref(null)
const deletingNs = ref(null)
const deleteConfirmText = ref('')
const deleteCloud = ref(false)

// 清空数据相关状态
const clearPreviewVisible = ref(false)
const clearPreviewLoading = ref(false)
const clearPreview = ref(null)
const clearingNs = ref(null)
const clearConfirmText = ref('')
const clearing = ref(false)

const createForm = ref({ name: '', display_name: '', description: '', is_default: false, create_on_m3: true })
const editForm = ref({ display_name: '', description: '', is_default: false })

// 从 M3 导入相关状态
const importVisible = ref(false)
const importLoading = ref(false)
const importing = ref(false)
const m3Candidates = ref([])
const selectedCandidates = ref([])
const importSearch = ref('')
const importFilteredCount = ref(0)

/**
 * M3 自带系统命名空间（matrix / memory / my_namespace_sys(_log) 等）：
 * 服务端候选列表已经剔除（权威判据在 `app/targets/m3/builtin_namespaces.py`），
 * 这里再挡一层，避免旧版服务端把系统命名空间带进弹框。
 */
/** 搜索过滤后的候选（弹框列表按名字模糊匹配） */
const visibleCandidates = computed(() => {
  const keyword = normalizeM3NamespaceName(importSearch.value)
  if (!keyword) return m3Candidates.value
  return m3Candidates.value.filter((item) => normalizeM3NamespaceName(item.name).includes(keyword))
})

/** 可勾选的候选数（已导入的不可再选） */
const candidateKey = item => JSON.stringify([item.target_id, item.name])
const selectableNames = computed(() =>
  m3Candidates.value.filter((item) => !item.already_imported).map(candidateKey),
)

/** 全选「当前搜索结果里可勾选的」，不动已导入项 */
function selectAllVisibleCandidates() {
  const visibleSelectable = visibleCandidates.value
    .filter((item) => !item.already_imported)
    .map(candidateKey)
  selectedCandidates.value = Array.from(new Set([...selectedCandidates.value, ...visibleSelectable]))
}

function clearSelectedCandidates() {
  selectedCandidates.value = []
}

const projectId = computed(() => projectStore.currentProjectId)

function isNamespaceSyncedToM3(ns) {
  return Boolean(ns?.exists_on_m3 || ns?.config?.m3_synced || ns?.m3_synced)
}

function namespaceM3StatusText(ns) {
  return ns?.exists_on_m3 ? '云端已存在' : '已同步到云端'
}

function formatPreviewMetric(value) {
  return value === undefined || value === null || value === '' ? '—' : value
}

/** 加载命名空间列表 */
async function fetchNamespaces() {
  if (!projectId.value) return
  loading.value = true
  try {
    const res = await request({
      url: `/v1/projects/${projectId.value}/namespaces`,
      method: 'get',
    })
    namespaces.value = res?.items || []
  } catch (err) {
    message.error(`加载命名空间失败: ${  err?.message || '网络错误'}`)
  } finally {
    loading.value = false
  }
}

/** 创建命名空间 */
async function doCreate() {
  if (createSubmitting.value) return
  const name = (createForm.value.name || '').trim()
  if (!name) { message.warning('请输入命名空间名称'); return }
  createSubmitting.value = true
  try {
    await request({
      url: `/v1/projects/${projectId.value}/namespaces`,
      method: 'post',
      data: createForm.value,
    })
    message.success('命名空间创建成功')
    createVisible.value = false
    createForm.value = { name: '', display_name: '', description: '', is_default: false, create_on_m3: true }
    await fetchNamespaces()
  } catch (err) {
    message.error(`创建失败: ${  err?.message || '网络错误'}`)
  } finally {
    createSubmitting.value = false
  }
}

/** 编辑命名空间 */
function openEdit(ns) {
  editingNs.value = ns
  editForm.value = { display_name: ns.display_name || '', description: ns.description || '', is_default: ns.is_default }
  editVisible.value = true
}
async function doEdit() {
  if (!editingNs.value) return
  try {
    await request({
      url: `/v1/namespaces/${editingNs.value.id}`,
      method: 'put',
      data: editForm.value,
    })
    message.success('更新成功')
    editVisible.value = false
    await fetchNamespaces()
  } catch (err) {
    message.error(`更新失败: ${  err?.message || '网络错误'}`)
  }
}

/** 删除命名空间：先预览影响范围 */
async function doDelete(ns) {
  deletingNs.value = ns
  deletePreview.value = null
  deleteConfirmText.value = ''
  deleteCloud.value = false
  deletePreviewVisible.value = true
  deletePreviewLoading.value = true
  try {
    const res = await request({
      url: `/v1/projects/${projectId.value}/namespaces/${ns.id}/delete-preview`,
      method: 'get',
    })
    deletePreview.value = res?.data || res || {}
  } catch (err) {
    deletePreviewVisible.value = false
    message.error(`删除预览生成失败: ${  err?.message || '网络错误'}`)
  } finally {
    deletePreviewLoading.value = false
  }
}
async function confirmDelete() {
  const ns = deletingNs.value
  if (!ns) return
  if (deleteConfirmText.value !== ns.name) {
    message.warning('请输入完整命名空间名称确认')
    return
  }
  try {
    const res = await request({
      url: `/v1/projects/${projectId.value}/namespaces/${ns.id}/delete`,
      method: 'post',
      data: { confirmation_text: deleteConfirmText.value, cascade: false, clear_smartqa_rule: false, delete_cloud: deleteCloud.value },
    })
    const cloudMsg = res?.data?.cloud_deleted ? '，已同时删除云端命名空间' : (res?.data?.cloud_error ? `，云端删除失败: ${  res.data.cloud_error}` : '')
    message.success(`已删除${  cloudMsg}`)
    deletePreviewVisible.value = false
    deleteCloud.value = false
    await fetchNamespaces()
  } catch (err) {
    message.error(`删除失败: ${  err?.message || '网络错误'}`)
  }
}


/** 清空数据：先预览 */
async function doClearData(ns) {
  clearingNs.value = ns
  clearPreview.value = null
  clearConfirmText.value = ''
  clearPreviewVisible.value = true
  clearPreviewLoading.value = true
  try {
    const res = await request({
      url: `/v1/projects/${projectId.value}/namespaces/${ns.id}/clear-preview`,
      method: 'get',
    })
    clearPreview.value = res?.data || res || {}
  } catch (err) {
    clearPreviewVisible.value = false
    message.error(`清空预览生成失败: ${  err?.message || '网络错误'}`)
  } finally {
    clearPreviewLoading.value = false
  }
}
async function confirmClearData() {
  const ns = clearingNs.value
  if (!ns) return
  if (clearConfirmText.value !== ns.name) {
    message.warning('请输入完整命名空间名称确认')
    return
  }
  clearing.value = true
  try {
    const res = await request({
      url: `/v1/projects/${projectId.value}/namespaces/${ns.id}/clear-data`,
      method: 'post',
      data: { confirmation_text: clearConfirmText.value, preview_key: clearPreview.value?.preview_key },
    })
    message.success(res?.message || '数据已清空')
    clearPreviewVisible.value = false
    await fetchNamespaces()
  } catch (err) {
    message.error(`清空失败: ${  err?.message || '网络错误'}`)
  } finally {
    clearing.value = false
  }
}

/** 设为默认 */
async function doSetDefault(ns) {
  try {
    await request({ url: `/v1/namespaces/${ns.id}/set-default`, method: 'post' })
    message.success(`已将 "${ns.name}" 设为默认命名空间`)
    await fetchNamespaces()
  } catch (err) {
    message.error(`操作失败: ${  err?.message || '网络错误'}`)
  }
}

/** 同步到 M3 */
async function doSyncM3(ns) {
  try {
    await request({ url: `/v1/namespaces/${ns.id}/sync-m3`, method: 'post' })
    message.success(`命名空间 "${ns.name}" 同步到 M3 成功`)
    await fetchNamespaces()
  } catch (err) {
    message.error(`同步失败: ${  err?.message || '网络错误'}`)
  }
}

/**
 * 蓝绿新建命名空间（用户 2026-10-10 口径：目标端硬边界变更的唯一正解）。
 *
 * 适用场景：目标命名空间里已有同名字段但类型与当前本体不一致，而 M3 不支持原地改字段类型
 * （只能删列重建，会丢该列数据）。蓝绿流程新建 `原名字_vn` 并在 M3 上创建，旧命名空间保留
 * 用于回滚；随后在新命名空间全量同步一次，再「设为默认」。
 */
async function doBlueGreen(ns) {
  Modal.confirm({
    title: '新建命名空间（蓝绿）',
    content: `将为「${ns.name}」新建一个副本命名空间（原名字加 _v2/_v3… 后缀）并在 M3 上创建；旧命名空间保留用于回滚。创建后请在新命名空间做一次全量同步，再把它设为默认命名空间。`,
    okText: '新建',
    cancelText: '取消',
    async onOk() {
      try {
        const res = await request({
          url: `/v1/projects/${projectId.value}/namespaces/${ns.id}/blue-green`,
          method: 'post',
        })
        const created = res?.data || res || {}
        message.success(`已新建命名空间 "${created.name || ''}"，请在新命名空间全量同步后设为默认`)
        await fetchNamespaces()
      } catch (err) {
        message.error(`蓝绿新建失败: ${err?.message || '网络错误'}`)
        // 抛出以保持弹框打开，避免"失败看起来像成功"
        return Promise.reject(err)
      }
    },
  })
}

/** 从 M3 获取候选命名空间 */
async function fetchM3Candidates() {
  importLoading.value = true
  importSearch.value = ''
  try {
    const res = await request({
      url: `/v1/projects/${projectId.value}/namespaces/import-from-m3`,
      method: 'get',
    })
    const rawItems = res?.candidates || res?.items || []
    // 防御性过滤：服务端已剔除 M3 系统命名空间，这里再挡一层（旧版服务端/异常数据）
    const { kept, filteredNames } = rejectM3BuiltinNamespaceCandidates(rawItems)
    m3Candidates.value = kept
    // 默认不勾选：几十个命名空间时「默认全选 + 一键导入」很容易误导
    selectedCandidates.value = []
    importFilteredCount.value = Math.max(
      Number(res?.filtered_count || 0) || 0,
      filteredNames.length,
    )
  } catch (err) {
    message.error(`获取 M3 命名空间失败: ${  err?.message || '网络错误'}`)
    m3Candidates.value = []
    importFilteredCount.value = 0
  } finally {
    importLoading.value = false
  }
}

/** 批量导入选中的命名空间 */
async function doBatchImport() {
  if (!selectedCandidates.value.length) {
    message.warning('请至少选择一个命名空间')
    return
  }
  importing.value = true
  try {
    const selectedSet = new Set(selectedCandidates.value)
    const items = m3Candidates.value.filter(item => selectedSet.has(candidateKey(item)))
    const res = await request({
      url: `/v1/projects/${projectId.value}/namespaces/batch-import`,
      method: 'post',
      data: { items },
    })
    message.success(res?.message || '导入完成')
    importVisible.value = false
    await fetchNamespaces()
  } catch (err) {
    message.error(`导入失败: ${  err?.message || '网络错误'}`)
  } finally {
    importing.value = false
  }
}

/** 打开导入弹窗 */
function openImport() {
  importVisible.value = true
  fetchM3Candidates()
}

onMounted(() => fetchNamespaces())
</script>

<template>
  <div class="ns-page">
    <div class="ns-top">
      <div>
        <h3>命名空间管理</h3>
        <p class="dim">
          M3 中所有数据（对象、关系、数据）都挂载在命名空间下，一个项目可管理多个命名空间
        </p>
      </div>
      <div style="display:flex;gap:8px">
        <a-button
          size="middle"
          @click="openImport"
        >
          从 M3 导入
        </a-button>
        <a-button
          type="primary"
          size="middle"
          @click="createVisible = true"
        >
          + 新建命名空间
        </a-button>
      </div>
    </div>

    <div
      v-if="loading"
      style="text-align:center;padding:40px;color:#94A3B8"
    >
      <a-spin />
    </div>

    <template v-else-if="namespaces.length === 0">
      <SyncEmptyState
        title="暂无命名空间"
        description="M3 中的对象、关系与数据都挂载在命名空间下。新建一个命名空间后即可开始本体结构与数据的同步。"
      >
        <template #action>
          <a-button
            type="primary"
            @click="createVisible = true"
          >
            + 新建命名空间
          </a-button>
        </template>
      </SyncEmptyState>
    </template>

    <template v-else>
      <div class="ns-card-grid">
        <div
          v-for="ns in namespaces"
          :key="ns.id"
          class="ns-card"
        >
          <div class="ns-card-head">
            <div class="ns-title-block">
              <strong class="ns-name">{{ ns.display_name || ns.name }}</strong>
              <span class="ns-code">{{ ns.name }}</span>
            </div>
            <div class="ns-status-row">
              <span
                v-if="ns.is_default"
                class="ns-status-pill ns-status-pill--default"
              >
                默认
              </span>
              <span
                v-if="isNamespaceSyncedToM3(ns)"
                class="ns-status-pill ns-status-pill--synced"
              >
                {{ namespaceM3StatusText(ns) }}
              </span>
              <span
                v-else
                class="ns-status-pill ns-status-pill--pending"
              >
                未推送
              </span>
            </div>
          </div>
          <p class="ns-desc">
            {{ ns.description || '暂无描述' }}
          </p>
          <div class="ns-action-row">
            <a-button
              v-if="!isNamespaceSyncedToM3(ns)"
              size="small"
              type="link"
              @click="doSyncM3(ns)"
            >
              同步到M3
            </a-button>
            <a-button
              v-if="!ns.is_default"
              size="small"
              type="link"
              @click="doSetDefault(ns)"
            >
              设为默认
            </a-button>
            <!-- 目标端硬边界变更（已有同名字段但类型不一致）的正解：蓝绿新建命名空间后全量同步 -->
            <a-button
              size="small"
              type="link"
              @click="doBlueGreen(ns)"
            >
              新建蓝绿副本
            </a-button>
            <a-button
              size="small"
              type="link"
              @click="openEdit(ns)"
            >
              编辑
            </a-button>
            <a-button
              size="small"
              type="link"
              @click="doClearData(ns)"
            >
              清空数据
            </a-button>
            <a-button
              size="small"
              type="link"
              danger
              @click="doDelete(ns)"
            >
              删除
            </a-button>
          </div>
        </div>
      </div>
    </template>

    <!-- 创建弹窗 -->
    <a-modal
      v-model:open="createVisible"
      title="新建命名空间"
      :width="480"
      :confirm-loading="createSubmitting"
      :ok-text="createSubmitting ? '正在创建' : '创建'"
      :cancel-button-props="{ disabled: createSubmitting }"
      :closable="!createSubmitting"
      :keyboard="!createSubmitting"
      :mask-closable="!createSubmitting"
      @ok="doCreate"
    >
      <a-form
        layout="vertical"
        :disabled="createSubmitting"
      >
        <a-form-item
          label="命名空间名称"
          required
        >
          <a-input
            v-model:value="createForm.name"
            placeholder="小写字母+数字+下划线，如 ns_project2"
          />
        </a-form-item>
        <a-form-item label="展示名称">
          <a-input
            v-model:value="createForm.display_name"
            placeholder="中文名称（选填）"
          />
        </a-form-item>
        <a-form-item label="描述">
          <a-textarea
            v-model:value="createForm.description"
            placeholder="用途说明（选填）"
            :rows="2"
          />
        </a-form-item>
        <a-form-item>
          <a-checkbox v-model:checked="createForm.is_default">
            设为默认命名空间
          </a-checkbox>
        </a-form-item>
        <a-form-item>
          <a-checkbox v-model:checked="createForm.create_on_m3">
            同时在 M3 上创建
          </a-checkbox>
        </a-form-item>
        <div
          v-if="createSubmitting"
          class="namespace-create-progress"
          role="status"
          aria-live="polite"
        >
          <a-spin size="small" />
          <span>{{ createForm.create_on_m3 ? '正在创建并写入 M3，请稍候…' : '正在创建命名空间，请稍候…' }}</span>
        </div>
      </a-form>
    </a-modal>

    <!-- 编辑弹窗 -->
    <a-modal
      v-model:open="editVisible"
      title="编辑命名空间"
      :width="400"
      @ok="doEdit"
    >
      <a-form layout="vertical">
        <a-form-item label="展示名称">
          <a-input v-model:value="editForm.display_name" />
        </a-form-item>
        <a-form-item label="描述">
          <a-textarea
            v-model:value="editForm.description"
            :rows="2"
          />
        </a-form-item>
        <a-form-item>
          <a-checkbox v-model:checked="editForm.is_default">
            设为默认
          </a-checkbox>
        </a-form-item>
      </a-form>
    </a-modal>

    <!-- 删除确认弹窗 -->
    <a-modal
      v-model:open="deletePreviewVisible"
      title="删除命名空间"
      :width="520"
      :footer="null"
    >
      <div
        v-if="deletePreviewLoading"
        style="text-align:center;padding:30px"
      >
        <a-spin /><p style="margin-top:8px;color:#94A3B8">
          正在生成删除预览...
        </p>
      </div>
      <template v-else-if="deletePreview">
        <div
          v-if="deletePreview.blocked"
          class="danger-note"
        >
          <strong>⚠ 删除被阻止：</strong>{{ deletePreview.block_reason || '系统或非空命名空间禁止删除' }}
        </div>
        <div
          v-if="deletePreview.warnings?.length"
          class="warning-list"
        >
          <div
            v-for="(w, i) in deletePreview.warnings"
            :key="i"
          >
            {{ w }}
          </div>
        </div>
        <div class="delete-preview">
          <div class="preview-grid">
            <div><span>类数量</span><b>{{ deletePreview.impact?.class_count ?? '—' }}</b></div>
            <div><span>关系类型数量</span><b>{{ deletePreview.impact?.relation_type_count ?? '—' }}</b></div>
            <div><span>对象数量</span><b>{{ deletePreview.impact?.object_count ?? '—' }}</b></div>
            <div><span>风险等级</span><b :style="{color: deletePreview.risk_level === 'L3' ? '#DC2626' : '#059669'}">{{ deletePreview.risk_level }}</b></div>
          </div>
          <div style="margin:12px 0">
            <a-checkbox v-model:checked="deleteCloud">
              同时删除云端 M3 命名空间
            </a-checkbox>
          </div>
          <div
            v-if="deletePreview.mql_preview"
            class="preview-code"
          >
            {{ deletePreview.mql_preview }}
          </div>
          <div style="margin-top:12px">
            <p style="margin-bottom:6px;font-size:12px;color:#64748B">
              请输入 <b>{{ deletePreview.confirmation_text }}</b> 确认删除：
            </p>
            <a-input
              v-model:value="deleteConfirmText"
              placeholder="输入命名空间名称确认"
            />
          </div>
        </div>
        <div style="margin-top:16px;text-align:right">
          <a-button
            style="margin-right:8px"
            @click="deletePreviewVisible = false"
          >
            取消
          </a-button>
          <a-button
            type="primary"
            danger
            :disabled="deleteConfirmText !== deletingNs?.name"
            @click="confirmDelete"
          >
            确认删除
          </a-button>
        </div>
      </template>
    </a-modal>

    <!-- 清空数据确认弹窗 -->
    <a-modal
      v-model:open="clearPreviewVisible"
      title="清空命名空间数据"
      :width="560"
      :footer="null"
    >
      <div
        v-if="clearPreviewLoading"
        style="text-align:center;padding:30px"
      >
        <a-spin /><p style="margin-top:8px;color:#94A3B8">
          正在查询命名空间内容...
        </p>
      </div>
      <template v-else-if="clearPreview">
        <div class="danger-note">
          <strong>⚠ 警告：此操作不可逆！</strong>将清空命名空间 <b>{{ clearPreview.namespace }}</b> 下的所有数据，包括：
        </div>
        <div
          class="delete-preview"
          style="margin-top:12px"
        >
          <div class="preview-grid">
            <div><span>类数量</span><b>{{ formatPreviewMetric(clearPreview.class_count) }}</b></div>
            <div><span>关系类型数量</span><b>{{ formatPreviewMetric(clearPreview.edge_type_count ?? clearPreview.relation_type_count) }}</b></div>
            <div><span>总数据行数</span><b>{{ formatPreviewMetric(clearPreview.total_data_rows) }}</b></div>
            <div><span>命名空间</span><b>{{ formatPreviewMetric(clearPreview.namespace) }}</b></div>
          </div>
          <div
            v-if="!clearPreview.class_count && !(clearPreview.edge_type_count ?? clearPreview.relation_type_count) && !clearPreview.total_data_rows"
            class="clear-empty-note"
          >
            当前命名空间没有查询到可清空的类、关系类型或数据行。
          </div>
          <!-- 类列表 -->
          <div
            v-if="clearPreview.classes?.length"
            style="margin-top:8px;max-height:200px;overflow:auto"
          >
            <div style="font-size:12px;font-weight:600;color:#475569;margin-bottom:4px">
              将清空的类（{{ clearPreview.classes.length }} 个）：
            </div>
            <div
              v-for="cls in clearPreview.classes"
              :key="cls.short_name"
              style="display:flex;justify-content:space-between;padding:4px 8px;background:#F8FAFC;border-radius:4px;margin-bottom:2px;font-size:12px"
            >
              <span>
                <b>{{ cls.display_name || cls.short_name }}</b>
                <em v-if="cls.short_name && cls.display_name !== cls.short_name">/{{ cls.short_name }}</em>
              </span>
              <span style="color:#94A3B8">{{ cls.row_count }} 行数据</span>
            </div>
          </div>
          <!-- 关系类型列表 -->
          <div
            v-if="clearPreview.edge_types?.length"
            style="margin-top:8px"
          >
            <div style="font-size:12px;font-weight:600;color:#475569;margin-bottom:4px">
              将删除的关系类型（{{ clearPreview.edge_types.length }} 个）：
            </div>
            <div
              v-for="edge in clearPreview.edge_types"
              :key="edge.name"
              style="padding:2px 8px;font-size:12px;font-family:monospace;color:#64748B"
            >
              {{ edge.name }}
            </div>
          </div>
          <!-- MQL 预览 -->
          <details
            v-if="clearPreview.mql_preview?.length"
            style="margin-top:8px"
          >
            <summary style="cursor:pointer;font-size:12px;color:#64748B">
              MQL 预览 ({{ clearPreview.mql_preview.length }} 条语句)
            </summary>
            <div
              class="preview-code"
              style="max-height:120px;margin-top:4px"
            >
              <div
                v-for="(stmt, i) in clearPreview.mql_preview"
                :key="i"
                style="font-family:monospace;font-size:11px"
              >
                {{ stmt }}
              </div>
            </div>
          </details>
          <div style="margin-top:12px">
            <p style="margin-bottom:6px;font-size:12px;color:#64748B">
              请输入 <b>{{ clearPreview.confirmation_text }}</b> 确认清空：
            </p>
            <a-input
              v-model:value="clearConfirmText"
              placeholder="输入命名空间名称确认"
            />
          </div>
        </div>
        <div style="margin-top:16px;text-align:right">
          <a-button
            style="margin-right:8px"
            @click="clearPreviewVisible = false"
          >
            取消
          </a-button>
          <a-button
            type="primary"
            danger
            :disabled="clearConfirmText !== clearingNs?.name"
            :loading="clearing"
            @click="confirmClearData"
          >
            确认清空
          </a-button>
        </div>
      </template>
    </a-modal>

    <!-- 从 M3 导入弹窗 -->
    <a-modal
      v-model:open="importVisible"
      title="从 M3 导入命名空间"
      :width="600"
      :footer="null"
      wrap-class-name="m3-import-modal"
    >
      <div class="m3i">
        <div class="m3i-hint">
          <p class="m3i-hint-line">
            M3 自带的系统命名空间（matrix、memory、my_namespace_sys 等）承载 M3 自身的元数据与日志，已自动隐藏，避免误导入后清空或改写 M3 自身数据。
          </p>
          <p v-if="importFilteredCount > 0" class="m3i-hint-line m3i-hint-line--muted">
            本次已过滤 {{ importFilteredCount }} 个系统命名空间
          </p>
        </div>

        <div v-if="importLoading" class="m3i-state">
          <a-spin />
          <p>正在查询 M3 服务器...</p>
        </div>

        <div v-else-if="m3Candidates.length === 0" class="m3i-state">
          <p class="m3i-state-title">M3 服务器上没有可导入的命名空间</p>
          <p class="m3i-state-sub">系统命名空间已自动过滤；如果 M3 上确有业务命名空间，请检查目标配置。</p>
        </div>

        <template v-else>
          <div class="m3i-toolbar">
            <a-input
              v-model:value="importSearch"
              class="m3i-search"
              placeholder="搜索命名空间"
              allow-clear
            />
            <div class="m3i-toolbar-actions">
              <a-button type="link" size="small" @click="selectAllVisibleCandidates">
                全选可见
              </a-button>
              <a-button
                type="link"
                size="small"
                :disabled="!selectedCandidates.length"
                @click="clearSelectedCandidates"
              >
                清空
              </a-button>
              <span class="m3i-selected-count">
                已选 {{ selectedCandidates.length }}<span class="m3i-dim"> / {{ selectableNames.length }}</span>
              </span>
            </div>
          </div>

          <div class="m3i-list">
            <a-checkbox-group
              v-model:value="selectedCandidates"
              class="m3i-group"
            >
              <div
                v-for="c in visibleCandidates"
                :key="candidateKey(c)"
                class="m3i-row"
                :class="{ 'is-imported': c.already_imported }"
              >
                <a-checkbox
                  :value="candidateKey(c)"
                  :disabled="c.already_imported"
                >
                  <span class="m3i-name">{{ c.name }} · {{ c.target_name }}</span>
                  <span
                    v-if="c.alias && c.alias !== c.name"
                    class="m3i-alias"
                  >{{ c.alias }}</span>
                </a-checkbox>
                <a-tag
                  v-if="c.already_imported"
                  class="m3i-tag"
                  color="green"
                >
                  已导入
                </a-tag>
              </div>
            </a-checkbox-group>
            <p v-if="visibleCandidates.length === 0" class="m3i-empty-inline">
              没有匹配「{{ importSearch }}」的命名空间
            </p>
          </div>

          <div class="m3i-footer">
            <span class="m3i-footer-hint">
              导入只登记命名空间，不会改动 M3 上的数据。
            </span>
            <div class="m3i-footer-actions">
              <a-button @click="importVisible = false">
                取消
              </a-button>
              <a-button
                type="primary"
                :loading="importing"
                :disabled="!selectedCandidates.length"
                @click="doBatchImport"
              >
                导入选中 ({{ selectedCandidates.length }})
              </a-button>
            </div>
          </div>
        </template>
      </div>
    </a-modal>
  </div>
</template>

<style scoped>
/* 页面留白由宿主卡片（.sync-target-component-shell）给一次，这里归零，避免三层叠加把内容挤窄。 */
.ns-page { padding: 0; }
.ns-top { display: flex; justify-content: space-between; align-items: flex-start; margin-bottom: 20px; }
.ns-top h3 { margin: 0 0 4px; font-size: 16px; font-weight: 600; }
.dim { color: #94A3B8; font-size: 13px; margin: 0; }
.ns-card-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(320px, 420px));
  justify-content: start;
  gap: 12px;
}
.ns-card {
  min-width: 0;
  max-width: 420px;
  display: grid;
  gap: 12px;
  align-content: space-between;
  padding: 14px 16px;
  background: #fff;
  border: 1px solid #E2E8F0;
  border-radius: 10px;
  box-shadow: 0 10px 24px rgba(15, 23, 42, 0.035);
}
.ns-card-head {
  min-width: 0;
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 10px;
}
.ns-title-block {
  min-width: 0;
  display: grid;
  gap: 5px;
}
.ns-name {
  min-width: 0;
  overflow: hidden;
  color: #1E293B;
  font-size: 15px;
  font-weight: 700;
  line-height: 20px;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.ns-code {
  width: fit-content;
  max-width: 100%;
  overflow: hidden;
  padding: 2px 7px;
  border-radius: 6px;
  background: #F1F5F9;
  color: #64748B;
  font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;
  font-size: 12px;
  line-height: 18px;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.ns-status-row {
  flex: 0 0 auto;
  display: flex;
  flex-wrap: wrap;
  justify-content: flex-end;
  gap: 5px;
  max-width: 132px;
}
.ns-status-pill {
  height: 22px;
  padding: 0 8px;
  border: 1px solid #CBD5E1;
  border-radius: 999px;
  background: #F8FAFC;
  color: #475569;
  font-size: 12px;
  font-weight: 700;
  line-height: 20px;
  white-space: nowrap;
}
.ns-status-pill--default {
  border-color: #C7D2FE;
  background: #EEF2FF;
  color: #4F46E5;
}
.ns-status-pill--synced {
  border-color: #BBF7D0;
  background: #F0FDF4;
  color: #15803D;
}
.ns-status-pill--pending {
  border-color: #E2E8F0;
  background: #F8FAFC;
  color: #64748B;
}
.ns-desc {
  min-height: 40px;
  margin: 0;
  overflow: hidden;
  color: #64748B;
  font-size: 13px;
  line-height: 20px;
  display: -webkit-box;
  -webkit-box-orient: vertical;
  -webkit-line-clamp: 2;
}
.ns-action-row {
  display: flex;
  flex-wrap: wrap;
  justify-content: flex-end;
  gap: 4px 8px;
  padding-top: 10px;
  border-top: 1px solid #F1F5F9;
}
.ns-action-row :deep(.ant-btn-link) {
  height: 26px;
  padding: 0;
  font-size: 12px;
  font-weight: 600;
}

.namespace-create-progress {
  display: flex;
  align-items: center;
  gap: 10px;
  margin-top: -4px;
  padding: 10px 12px;
  border: 1px solid #C7D2FE;
  border-radius: 8px;
  background: #EEF2FF;
  color: #4338CA;
  font-size: 13px;
}

.delete-preview { font-size:12px; color:#334155; }
.preview-grid { display:grid; grid-template-columns:repeat(4,1fr); gap:8px; margin-bottom:12px; }
.preview-grid>div { background:#F8FAFC; border:1px solid #E2E8F0; border-radius:6px; padding:8px; }
.preview-grid span { display:block; color:#64748B; margin-bottom:4px; }
.preview-grid b { color:#0F172A; }
.danger-note { padding:8px 10px; border:1px solid #FECACA; background:#FEF2F2; color:#991B1B; border-radius:6px; margin-bottom:10px; }
.warning-list { padding:8px 10px; background:#FFFBEB; border:1px solid #FDE68A; color:#92400E; border-radius:6px; margin-bottom:10px; }
.preview-code { max-height:180px; overflow:auto; padding:10px; background:#0F172A; color:#E2E8F0; border-radius:6px; font-size:12px; }
.clear-empty-note { margin: 8px 0 10px; padding: 9px 10px; border: 1px solid #E2E8F0; border-radius: 6px; background: #F8FAFC; color: #64748B; }
.delete-preview em { margin-left: 3px; color: #94A3B8; font-style: normal; font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace; }

/* ── 从 M3 导入命名空间弹框 ──────────────────────────────────────────────── */
.m3i { display: flex; flex-direction: column; gap: 12px; }
.m3i-hint {
  padding: 10px 12px;
  border: 1px solid #E2E8F0;
  border-radius: 8px;
  background: #F8FAFC;
}
.m3i-hint-line {
  margin: 0;
  color: #475569;
  font-size: 12px;
  line-height: 1.65;
}
.m3i-hint-line--muted { margin-top: 2px; color: #94A3B8; }
.m3i-state { padding: 40px 0; text-align: center; color: #94A3B8; }
.m3i-state p { margin: 0; }
.m3i-state-title { margin-bottom: 4px !important; color: #475569; font-size: 14px; }
.m3i-state-sub { font-size: 12px; }
.m3i-state .ant-spin { margin-bottom: 8px; }
.m3i-toolbar { display: flex; align-items: center; justify-content: space-between; gap: 12px; }
.m3i-search { max-width: 240px; }
.m3i-toolbar-actions { display: flex; align-items: center; gap: 2px; }
.m3i-selected-count { margin-left: 6px; color: #0F172A; font-size: 12px; font-weight: 500; }
.m3i-dim { color: #94A3B8; font-weight: 400; }
.m3i-list {
  min-height: 140px;
  max-height: 46vh;
  padding: 4px;
  overflow-y: auto;
  border: 1px solid #E2E8F0;
  border-radius: 10px;
  background: #FFFFFF;
}
.m3i-group { display: flex; flex-direction: column; gap: 2px; width: 100%; }
.m3i-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  padding: 7px 10px;
  border-radius: 8px;
  transition: background-color .15s ease;
}
.m3i-row:hover { background: #F8FAFC; }
.m3i-row.is-imported { opacity: .72; }
.m3i-row .ant-checkbox-wrapper { display: flex; align-items: center; min-width: 0; }
.m3i-name {
  font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;
  font-size: 13px;
  color: #0F172A;
  word-break: break-all;
}
.m3i-alias { margin-left: 8px; color: #94A3B8; font-size: 12px; }
.m3i-tag { flex: none; margin-left: 8px; }
.m3i-empty-inline { margin: 0; padding: 28px 0; text-align: center; color: #94A3B8; font-size: 12px; }
.m3i-footer { display: flex; align-items: center; justify-content: space-between; gap: 12px; }
.m3i-footer-hint { color: #94A3B8; font-size: 12px; }
.m3i-footer-actions { display: flex; gap: 8px; }
</style>

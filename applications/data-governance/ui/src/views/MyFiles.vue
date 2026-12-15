<script setup>
import { ref, reactive, computed, onMounted } from 'vue'
import { message, Modal } from 'ant-design-vue'
import request from '@/utils/request'
import { useAiRuntimeStore } from '@/stores/ai-runtime'
import { renderMarkdownDocument } from '@/utils/markdownDocument.js'
import { t } from '@/i18n'

const aiRuntimeStore = useAiRuntimeStore()

// 筛选条件
const filters = reactive({
  source: 'all',
  project_id: undefined,
  file_type: undefined
})

// 分页
const pagination = reactive({
  current: 1,
  pageSize: 20,
  total: 0
})

// 数据
const loading = ref(false)
const fileList = ref([])
const projectOptions = ref([])

// 预览抽屉
const previewVisible = ref(false)
const previewLoading = ref(false)
const previewFile = ref(null)
const previewContent = ref('')
const previewType = ref('text') // text | markdown | table | image
const previewMarkdown = computed(() => (
  previewType.value === 'markdown' ? renderMarkdownDocument(previewContent.value) : ''
))

// 运行结果
const runLoading = ref(false)
const runResult = ref('')
const showRunResult = ref(false)

// 统计
const stats = reactive({
  total_files: 0,
  total_size: 0,
  uploaded_count: 0,
  ai_generated_count: 0,
})

// 回收站
const activeTab = ref('files')
const recycleBinList = ref([])
const recycleBinLoading = ref(false)
const recycleBinPagination = reactive({ current: 1, pageSize: 20, total: 0 })

// 来源选项
const sourceOptions = [
  { label: t('全部'), value: 'all' },
  { label: t('我上传的'), value: 'uploaded' },
  { label: t('AI生成的'), value: 'ai_generated' }
]

// 文件类型选项
const fileTypeOptions = [
  { label: t('全部类型'), value: undefined },
  { label: 'Python (.py)', value: 'py' },
  { label: 'JSON (.json)', value: 'json' },
]
// 表格列定义
// 用户 2026-09-30：收窄次要列、压缩操作列 —— 原来固定宽度相加（100+100+150+240=590）已占满右栏表格宽（约 622px），
// 「文件名」只剩 ~32px 被截成 "session-b-read….」，截图自查时发现。现在把宽度还给文件名。
const columns = [
  { title: t('文件名'), dataIndex: 'name', key: 'name', ellipsis: true, width: 220 },
  { title: t('大小'), dataIndex: 'size', key: 'size', width: 76 },
  { title: t('来源'), dataIndex: 'source', key: 'source', width: 84 },
  { title: t('项目'), dataIndex: 'project_name', key: 'project_name', width: 78, ellipsis: true },
  { title: t('创建时间'), dataIndex: 'created_at', key: 'created_at', width: 150 },
  { title: t('操作'), key: 'action', width: 176, fixed: 'right' }
]

// 格式化文件大小
function formatFileSize(bytes) {
  if (!bytes || bytes === 0) return '0 B'
  const units = ['B', 'KB', 'MB', 'GB']
  let i = 0
  let size = bytes
  while (size >= 1024 && i < units.length - 1) {
    size /= 1024
    i++
  }
  return `${size.toFixed(i === 0 ? 0 : 1)} ${units[i]}`
}

// 格式化时间
function formatTime(dateStr) {
  if (!dateStr) return '-'
  const d = new Date(dateStr)
  const now = new Date()
  const diffMs = now - d
  if (diffMs < 60000) return t('刚刚')
  if (diffMs < 3600000) return t('{0} 分钟前', [Math.floor(diffMs / 60000)])
  if (diffMs < 86400000) return t('{0} 小时前', [Math.floor(diffMs / 3600000)])
  const year = d.getFullYear()
  const month = String(d.getMonth() + 1).padStart(2, '0')
  const day = String(d.getDate()).padStart(2, '0')
  const hour = String(d.getHours()).padStart(2, '0')
  const min = String(d.getMinutes()).padStart(2, '0')
  return `${year}-${month}-${day} ${hour}:${min}`
}

// 来源标签
function sourceLabel(source) {
  const map = { uploaded: t('我上传的'), ai_generated: t('AI生成') }
  return map[source] || source || '-'
}

// 是否为 Python 文件
function isPythonFile(record) {
  return record.name?.endsWith('.py')
}

// 获取文件列表
async function fetchFiles() {
  loading.value = true
  try {
    const params = {
      page: pagination.current,
      page_size: pagination.pageSize
    }
    if (filters.source !== 'all') params.source = filters.source
    if (filters.project_id) params.project_id = filters.project_id
    if (filters.file_type) params.file_type = filters.file_type

    const res = await request.get('/v1/my-files', { params })
    const rawItems = res.items || res.list || res || []
    fileList.value = rawItems.map(f => ({
      id: f.file_id,
      name: f.file_name,
      size: f.file_size,
      source: f.source || (['workspace_script', 'workspace_output'].includes(f.module) ? 'ai_generated' : 'uploaded'),
      project_id: f.project_id,
      project_name: f.project_name || t('项目 {0}', [f.project_id]),
      created_at: f.created_at,
      file_type: f.file_type,
      module: f.module,
    }))
    pagination.total = res.total || fileList.value.length
  } catch (e) {
    console.error(t('获取文件列表失败:'), e)
  } finally {
    loading.value = false
  }
}

// 获取项目列表（用于筛选下拉）
async function fetchProjects() {
  try {
    const res = await request.get('/v1/projects', { params: { page_size: 100 } })
    const list = res.items || res.list || res || []
    projectOptions.value = list.map(p => ({ label: p.name, value: p.id }))
  } catch (e) {
    console.error(t('获取项目列表失败:'), e)
  }
}

// 预览文件
async function handlePreview(record) {
  previewFile.value = record
  previewVisible.value = true
  previewLoading.value = true
  previewContent.value = ''
  showRunResult.value = false
  runResult.value = ''

  // 判断预览类型
  const ext = record.name?.split('.').pop()?.toLowerCase()
  if (['md', 'markdown'].includes(ext)) {
    previewType.value = 'markdown'
  } else if (['csv', 'xlsx', 'xls'].includes(ext)) {
    previewType.value = 'table'
  } else if (['png', 'jpg', 'jpeg', 'gif', 'svg'].includes(ext)) {
    previewType.value = 'image'
  } else {
    previewType.value = 'text'
  }

  try {
    const res = await request.get(`/v1/my-files/${record.id}/preview`)
    if (res.type === 'table') {
      previewType.value = 'table'
      previewContent.value = res
    } else if (res.type === 'code') {
      // 后端按扩展名判定的文本类文件：Markdown 仍走渲染分支
      previewType.value = previewType.value === 'markdown' ? 'markdown' : 'text'
      previewContent.value = res.content || ''
    } else {
      previewType.value = previewType.value === 'markdown' ? 'markdown' : 'text'
      previewContent.value = res.content || JSON.stringify(res, null, 2)
    }
  } catch (e) {
    previewContent.value = t('预览加载失败')
  } finally {
    previewLoading.value = false
  }
}

// 下载文件
async function handleDownload(record) {
  try {
    const res = await request.get(`/v1/my-files/${record.id}/download`, { responseType: 'blob' })
    const blob = res instanceof Blob ? res : new Blob([res])
    const url = window.URL.createObjectURL(blob)
    const link = document.createElement('a')
    link.href = url
    link.download = record.name || 'download'
    document.body.appendChild(link)
    link.click()
    document.body.removeChild(link)
    window.setTimeout(() => window.URL.revokeObjectURL(url), 30_000)
  } catch (e) {
    message.error(t('下载失败'))
  }
}

// 运行 Python 文件
async function handleRun(record) {
  if (!isPythonFile(record)) return
  runLoading.value = true
  showRunResult.value = true
  runResult.value = t('正在执行...')

  // 如果抽屉未打开，打开它
  if (!previewVisible.value) {
    previewFile.value = record
    previewVisible.value = true
    previewContent.value = ''
    previewType.value = 'text'
  }

  try {
    const res = await request.post(`/v1/my-files/${record.id}/run`)
    const result = res.result || res
    if (result.success) {
      runResult.value = result.stdout || t('执行完成（无输出）')
      if (result.stderr) {
        runResult.value += `\n\n[stderr]\n${  result.stderr}`
      }
    } else {
      runResult.value = t('执行失败:\n{0}', [result.stderr || result.error || t('未知错误')])
    }
  } catch (e) {
    runResult.value = t('执行失败: {0}', [e.message || t('未知错误')])
  } finally {
    runLoading.value = false
  }
}

// 发送给 AI
async function handleSendToAI(record) {
  const projectId = record.project_id ? Number(record.project_id) : undefined
  aiRuntimeStore.openWorkbench()
  try {
    await aiRuntimeStore.sendWorkbenchMessage({
      content: t('请帮我分析文件「{0}」（文件ID: {1}）', [record.name, record.id]),
      projectId,
      module: 'my_files',
      executionContext: {
        source: 'my_files',
        file_id: record.id,
        file_name: record.name,
        file_type: record.file_type,
        project_id: projectId || null,
      },
    })
  } catch (e) {
    message.error(t('发送失败'))
  }
}

// 获取统计
async function fetchStats() {
  try {
    const res = await request.get('/v1/my-files/stats')
    stats.total_files = res.total_files || 0
    stats.total_size = res.total_size || 0
    stats.uploaded_count = res.by_source?.uploaded_count || 0
    stats.ai_generated_count = res.by_source?.ai_generated_count || 0
  } catch (e) {
    console.error(t('获取统计失败:'), e)
  }
}

// 一键清理 AI 生成的中间产物（软删除到回收站）
const cleanupLoading = ref(false)
async function handleCleanupAiGenerated() {
  if (!stats.ai_generated_count) {
    message.info(t('当前没有 AI 生成的文件可清理'))
    return
  }
  Modal.confirm({
    title: t('清理 AI 生成的中间产物'),
    content: t('将把 {0} 个 AI 生成的文件移入回收站（可在回收站恢复）。确定继续？', [stats.ai_generated_count]),
    okText: t('清理'),
    okType: 'danger',
    onOk: async () => {
      cleanupLoading.value = true
      try {
        const res = await request.post('/v1/my-files/cleanup-ai-generated')
        message.success(t('已清理 {0} 个 AI 生成文件', [res.cleaned_count || 0]))
        fetchFiles()
        fetchStats()
      } catch (e) {
        message.error(t('清理失败'))
      } finally {
        cleanupLoading.value = false
      }
    },
  })
}

// 一键清空回收站
async function handleEmptyRecycleBin() {
  Modal.confirm({
    title: t('清空回收站'),
    content: t('回收站中的所有文件将被永久删除，不可恢复。确定继续？'),
    okText: t('清空'),
    okType: 'danger',
    onOk: async () => {
      try {
        const res = await request.post('/v1/my-files/empty-recycle-bin')
        message.success(t('已永久删除 {0} 个文件', [res.cleaned_count || 0]))
        fetchRecycleBin()
        fetchStats()
      } catch (e) {
        message.error(t('清空失败'))
      }
    },
  })
}

// 删除文件（移至回收站）
async function handleDelete(record) {
  try {
    await request.delete(`/v1/my-files/${record.id}`)
    message.success(t('已移至回收站'))
    fetchFiles()
    fetchStats()
  } catch (e) {
    message.error(t('删除失败'))
  }
}

// 获取回收站列表
async function fetchRecycleBin() {
  recycleBinLoading.value = true
  try {
    const res = await request.get('/v1/my-files/recycle-bin', {
      params: { page: recycleBinPagination.current, page_size: recycleBinPagination.pageSize }
    })
    const rawItems = res.items || []
    recycleBinList.value = rawItems.map(f => ({
      id: f.file_id,
      name: f.file_name,
      size: f.file_size,
      file_type: f.file_type,
      project_id: f.project_id,
      deleted_at: f.deleted_at,
      created_at: f.created_at,
    }))
    recycleBinPagination.total = res.total || 0
  } catch (e) {
    console.error(t('获取回收站失败:'), e)
  } finally {
    recycleBinLoading.value = false
  }
}

// 恢复文件
async function handleRestore(record) {
  try {
    await request.post(`/v1/my-files/recycle-bin/${record.id}/restore`)
    message.success(t('已恢复'))
    fetchRecycleBin()
    fetchFiles()
    fetchStats()
  } catch (e) {
    message.error(t('恢复失败'))
  }
}

// 永久删除
async function handlePermanentDelete(record) {
  try {
    await request.delete(`/v1/my-files/recycle-bin/${record.id}`)
    message.success(t('已永久删除'))
    fetchRecycleBin()
    fetchStats()
  } catch (e) {
    message.error(t('删除失败'))
  }
}

// 回收站分页变化
function handleRecycleBinTableChange(pag) {
  recycleBinPagination.current = pag.current
  recycleBinPagination.pageSize = pag.pageSize
  fetchRecycleBin()
}

// Tab 切换
function handleTabChange(key) {
  if (key === 'recycle-bin') {
    fetchRecycleBin()
  }
}

// 表格分页变化
function handleTableChange(pag) {
  pagination.current = pag.current
  pagination.pageSize = pag.pageSize
  fetchFiles()
}

// 筛选变化
function handleFilterChange() {
  pagination.current = 1
  fetchFiles()
}

onMounted(() => {
  fetchFiles()
  fetchProjects()
  fetchStats()
})
</script>

<template>
  <div class="my-files-page">
    <!-- 页面标题（用户 2026-09-30：与「资料库」区分开 —— 这里是跨项目文件总表 + 回收站） -->
    <div class="page-header">
      <h2>{{ $t('文件与回收站') }}</h2>
      <p>{{ $t('跨项目汇总你上传与 AI 生成的文件；删除的文件在这里的回收站恢复。项目内的资料请看左侧「资料库」。') }}</p>
    </div>

    <!-- 统计卡片 -->
    <div class="stats-cards">
      <div class="stat-card">
        <div class="stat-value">
          {{ stats.total_files }}
        </div>
        <div class="stat-label"> {{ $t('文件总数') }} </div>
      </div>
      <div class="stat-card">
        <div class="stat-value">
          {{ formatFileSize(stats.total_size) }}
        </div>
        <div class="stat-label"> {{ $t('总大小') }} </div>
      </div>
      <div class="stat-card">
        <div class="stat-value">
          {{ stats.uploaded_count }}
        </div>
        <div class="stat-label"> {{ $t('我上传的') }} </div>
      </div>
      <div class="stat-card">
        <div class="stat-value">
          {{ stats.ai_generated_count }}
        </div>
        <div class="stat-label"> {{ $t('AI 生成的') }} </div>
      </div>
    </div>

    <!-- 垃圾清理 -->
    <div class="cleanup-bar">
      <span class="cleanup-hint">{{ $t('AI 生成的文件为建模过程中的中间产物，可一键清理释放空间。') }}</span>
      <div class="cleanup-actions">
        <a-button
          :loading="cleanupLoading"
          danger
          size="small"
          @click="handleCleanupAiGenerated"
        > {{ $t('清理 AI 生成文件') }} </a-button>
        <a-button size="small" @click="handleEmptyRecycleBin">{{ $t('清空回收站') }}</a-button>
      </div>
    </div>

    <!-- Tabs: 我的文件 / 回收站 -->
    <a-tabs
      v-model:active-key="activeTab"
      @change="handleTabChange"
    >
      <a-tab-pane
        key="files"
        :tab="$t('我的文件')"
      >
        <!-- 筛选栏 -->
        <div class="filter-bar">
          <div class="filter-item">
            <span class="filter-label">{{ $t('来源') }}</span>
            <a-select
              v-model:value="filters.source"
              :options="sourceOptions"
              style="width: 140px"
              @change="handleFilterChange"
            />
          </div>
          <div class="filter-item">
            <span class="filter-label">{{ $t('项目') }}</span>
            <a-select
              v-model:value="filters.project_id"
              :options="projectOptions"
              :placeholder="$t('全部项目')"
              allow-clear
              style="width: 180px"
              @change="handleFilterChange"
            />
          </div>
          <div class="filter-item">
            <span class="filter-label">{{ $t('文件类型') }}</span>
            <a-select
              v-model:value="filters.file_type"
              :options="fileTypeOptions"
              :placeholder="$t('全部类型')"
              allow-clear
              style="width: 150px"
              @change="handleFilterChange"
            />
          </div>
        </div>

        <!-- 文件列表表格 -->
        <div class="table-wrapper">
          <a-table
            :columns="columns"
            :data-source="fileList"
            :loading="loading"
            :pagination="{
              current: pagination.current,
              pageSize: pagination.pageSize,
              total: pagination.total,
              showSizeChanger: true,
              showTotal: (total) => $t('共 \u007b0\u007d 个文件', [total])
            }"
            row-key="id"
            :scroll="{ x: 900 }"
            @change="handleTableChange"
          >
            <template #bodyCell="{ column, record }">
              <template v-if="column.key === 'name'">
                <span class="file-name">{{ record.name }}</span>
              </template>
              <template v-else-if="column.key === 'size'">
                {{ formatFileSize(record.size) }}
              </template>
              <template v-else-if="column.key === 'source'">
                <a-tag :color="record.source === 'ai_generated' ? 'purple' : 'blue'">
                  {{ sourceLabel(record.source) }}
                </a-tag>
              </template>
              <template v-else-if="column.key === 'created_at'">
                {{ formatTime(record.created_at) }}
              </template>
              <template v-else-if="column.key === 'action'">
                <div class="action-btns">
                  <a-button
                    type="link"
                    size="small"
                    @click="handlePreview(record)"
                  > {{ $t('预览') }} </a-button>
                  <a-button
                    type="link"
                    size="small"
                    @click="handleDownload(record)"
                  > {{ $t('下载') }} </a-button>
                  <a-button
                    v-if="isPythonFile(record)"
                    type="link"
                    size="small"
                    @click="handleRun(record)"
                  > {{ $t('运行') }} </a-button>
                  <a-button
                    type="link"
                    size="small"
                    @click="handleSendToAI(record)"
                  > {{ $t('发送给AI') }} </a-button>
                  <a-popconfirm
                    :title="$t('确定删除此文件？删除后可在回收站恢复。')"
                    @confirm="handleDelete(record)"
                  >
                    <a-button
                      type="link"
                      size="small"
                      danger
                    > {{ $t('删除') }} </a-button>
                  </a-popconfirm>
                </div>
              </template>
            </template>
          </a-table>
        </div>
      </a-tab-pane>

      <a-tab-pane
        key="recycle-bin"
        :tab="$t('回收站')"
      >
        <div class="table-wrapper">
          <a-table
            :columns="[
              { title: $t('文件名'), dataIndex: 'name', key: 'name', ellipsis: true },
              { title: $t('大小'), dataIndex: 'size', key: 'size', width: 100 },
              { title: $t('删除时间'), dataIndex: 'deleted_at', key: 'deleted_at', width: 170 },
              { title: $t('操作'), key: 'action', width: 180, fixed: 'right' }
            ]"
            :data-source="recycleBinList"
            :loading="recycleBinLoading"
            :pagination="{
              current: recycleBinPagination.current,
              pageSize: recycleBinPagination.pageSize,
              total: recycleBinPagination.total,
              showSizeChanger: true,
              showTotal: (total) => $t('共 \u007b0\u007d 个文件', [total])
            }"
            row-key="id"
            @change="handleRecycleBinTableChange"
          >
            <template #bodyCell="{ column, record }">
              <template v-if="column.key === 'size'">
                {{ formatFileSize(record.size) }}
              </template>
              <template v-else-if="column.key === 'deleted_at'">
                {{ formatTime(record.deleted_at) }}
              </template>
              <template v-else-if="column.key === 'action'">
                <div class="action-btns">
                  <a-button
                    type="link"
                    size="small"
                    @click="handleRestore(record)"
                  > {{ $t('恢复') }} </a-button>
                  <a-popconfirm
                    :title="$t('永久删除后不可恢复，确定继续？')"
                    @confirm="handlePermanentDelete(record)"
                  >
                    <a-button
                      type="link"
                      size="small"
                      danger
                    > {{ $t('永久删除') }} </a-button>
                  </a-popconfirm>
                </div>
              </template>
            </template>
          </a-table>
        </div>
      </a-tab-pane>
    </a-tabs>

    <!-- 预览抽屉 -->
    <a-drawer
      :open="previewVisible"
      :title="previewFile?.name || $t('文件预览')"
      placement="right"
      :width="640"
      @close="previewVisible = false"
    >
      <div
        v-if="previewLoading"
        class="preview-loading"
      >
        <a-spin :tip="$t('加载中...')" />
      </div>
      <div
        v-else
        class="preview-content"
      >
        <!-- 文本/代码预览 -->
        <div
          v-if="previewType === 'text'"
          class="code-preview"
        >
          <pre><code>{{ previewContent }}</code></pre>
        </div>
        <!-- Markdown 预览（安全渲染：丢弃原始 HTML、过滤危险协议） -->
        <div
          v-else-if="previewType === 'markdown'"
          class="markdown-preview markdown-body"
          v-html="previewMarkdown"
        />
        <!-- 图片预览 -->
        <div
          v-else-if="previewType === 'image'"
          class="image-preview"
        >
          <img
            :src="previewContent"
            :alt="$t('文件预览')"
            style="max-width: 100%"
          >
        </div>
        <!-- 表格预览 -->
        <div
          v-else-if="previewType === 'table'"
          class="table-preview"
        >
          <table
            v-if="previewContent?.headers"
            class="csv-table"
          >
            <thead>
              <tr>
                <th
                  v-for="(h, i) in previewContent.headers"
                  :key="i"
                >
                  {{ h }}
                </th>
              </tr>
            </thead>
            <tbody>
              <tr
                v-for="(row, ri) in previewContent.rows"
                :key="ri"
              >
                <td
                  v-for="(cell, ci) in row"
                  :key="ci"
                >
                  {{ cell }}
                </td>
              </tr>
            </tbody>
          </table>
          <p
            v-else
            class="preview-empty"
          > {{ $t('无法解析表格内容') }} </p>
        </div>
      </div>

      <!-- 运行结果 -->
      <div
        v-if="showRunResult"
        class="run-result-section"
      >
        <div class="run-result-header">
          <strong>{{ $t('执行结果') }}</strong>
          <a-spin
            v-if="runLoading"
            size="small"
          />
        </div>
        <pre class="run-result-output">{{ runResult }}</pre>
      </div>
    </a-drawer>
  </div>
</template>

<style scoped>
.my-files-page {
  padding: 32px;
  max-width: 1200px;
  margin: 0 auto;
}

.page-header {
  margin-bottom: 24px;
}

.page-header h2 {
  font-size: 22px;
  font-weight: 600;
  color: #1e293b;
  margin: 0 0 4px 0;
}

.page-header p {
  font-size: 14px;
  color: #64748b;
  margin: 0;
}

.stats-cards {
  display: grid;
  grid-template-columns: repeat(4, 1fr);
  gap: 16px;
  margin-bottom: 24px;
}

.stat-card {
  background: #fff;
  border: 1px solid #e2e8f0;
  border-radius: 8px;
  padding: 20px;
  text-align: center;
}

.stat-value {
  font-size: 24px;
  font-weight: 600;
  color: #1e293b;
  margin-bottom: 4px;
}

.stat-label {
  font-size: 13px;
  color: #64748b;
}

.cleanup-bar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 16px;
  margin-bottom: 16px;
  padding: 12px 16px;
  background: #fff7ed;
  border: 1px solid #fed7aa;
  border-radius: 8px;
}

.cleanup-hint {
  font-size: 13px;
  color: #9a3412;
}

.cleanup-actions {
  display: flex;
  gap: 8px;
  flex-shrink: 0;
}

.filter-bar {
  display: flex;
  gap: 16px;
  align-items: center;
  margin-bottom: 20px;
  padding: 16px 20px;
  background: #fff;
  border-radius: 8px;
  border: 1px solid #e2e8f0;
}

.filter-item {
  display: flex;
  align-items: center;
  gap: 8px;
}

.filter-label {
  font-size: 13px;
  color: #64748b;
  white-space: nowrap;
}

.table-wrapper {
  background: #fff;
  border-radius: 8px;
  border: 1px solid #e2e8f0;
  padding: 16px;
}

.file-name {
  font-weight: 500;
  color: #1e293b;
}

.action-btns {
  display: flex;
  gap: 4px;
}
.preview-loading {
  display: flex;
  justify-content: center;
  align-items: center;
  min-height: 200px;
}

.preview-content {
  margin-bottom: 16px;
}

.code-preview pre {
  background: #f8fafc;
  border: 1px solid #e2e8f0;
  border-radius: 6px;
  padding: 16px;
  overflow-x: auto;
  font-size: 13px;
  line-height: 1.6;
  max-height: 500px;
  overflow-y: auto;
}

.code-preview code {
  font-family: 'SF Mono', 'Fira Code', 'Fira Mono', Menlo, monospace;
  color: #334155;
}

.image-preview {
  text-align: center;
  padding: 16px;
}

/* Markdown 预览：与「文档资料」预览同款版式（排版来自全局 .markdown-body） */
.markdown-preview {
  background: #fff;
  border: 1px solid #e2e8f0;
  border-radius: 6px;
  padding: 20px 24px;
  max-height: 500px;
  overflow-y: auto;
  font-size: 14px;
  line-height: 1.75;
  color: #1f2937;
  word-break: break-word;
}

.markdown-preview :deep(img) {
  max-width: 100%;
}

.table-preview {
  overflow-x: auto;
}

.csv-table {
  width: 100%;
  border-collapse: collapse;
  font-size: 12px;
}

.csv-table th,
.csv-table td {
  border: 1px solid #e2e8f0;
  padding: 6px 10px;
  text-align: left;
  white-space: nowrap;
  max-width: 200px;
  overflow: hidden;
  text-overflow: ellipsis;
}

.csv-table th {
  background: #f1f5f9;
  font-weight: 600;
  color: #475569;
}

.csv-table tbody tr:hover {
  background: #f8fafc;
}

.preview-empty {
  color: #94a3b8;
  text-align: center;
  padding: 32px;
}

.run-result-section {
  margin-top: 24px;
  border-top: 1px solid #e2e8f0;
  padding-top: 16px;
}

.run-result-header {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-bottom: 12px;
}

.run-result-output {
  background: #1e293b;
  color: #e2e8f0;
  border-radius: 6px;
  padding: 16px;
  font-size: 13px;
  line-height: 1.6;
  overflow-x: auto;
  max-height: 300px;
  overflow-y: auto;
  font-family: 'SF Mono', 'Fira Code', 'Fira Mono', Menlo, monospace;
}

@media (max-width: 768px) {
  .my-files-page {
    padding: 16px;
  }
  .stats-cards {
    grid-template-columns: repeat(2, 1fr);
  }
  .filter-bar {
    flex-direction: column;
    align-items: flex-start;
  }
}
</style>

<style scoped>
/* 用户 2026-09-30：文件与回收站改为**项目右栏标签**后的窄栏适配 ——
   ①根节点占满 flex 主轴（右栏内容区是 flex 行，默认 flex:0 1 auto 不拉伸会被压缩）；
   ②统计卡与页头允许换行；
   ③表格容器内横向滚动、单元格不换行（宁横滚不竖排）。 */
.my-files-page {
  flex: 1 1 auto;
  width: 100%;
  min-width: 0;
  overflow-x: hidden;
}
.my-files-page .page-header,
.my-files-page .stats-cards {
  flex-wrap: wrap;
  min-width: 0;
}
.my-files-page .stats-cards > * { flex: 1 1 160px; min-width: 140px; }
.my-files-page :deep(.ant-table-wrapper),
.my-files-page :deep(.ant-table-content),
.my-files-page :deep(.ant-table-body) { overflow-x: auto; }
.my-files-page :deep(.ant-table-thead > tr > th),
.my-files-page :deep(.ant-table-tbody > tr > td) { white-space: nowrap; }
</style>

<style scoped>
/* 用户 2026-09-30：右栏 720px 里「预览 / 下载 / 发送给AI / 删除」四个动作在 176px 操作列里偏挤，
   最右侧的「删除」会被压到边缘。这里统一收紧按钮字号与间距，让四个动作完整可读。 */
.my-files-page :deep(.ant-table-tbody .ant-btn-link),
.my-files-page :deep(.ant-table-tbody .ant-btn) {
  padding: 0 4px;
  font-size: 12px;
  height: 22px;
}
.my-files-page :deep(.ant-table-tbody td .ant-space) { gap: 2px !important; }
.my-files-page :deep(.ant-table-tbody td .ant-space-item) { margin-right: 0 !important; }
.my-files-page :deep(.ant-table-thead > tr > th),
.my-files-page :deep(.ant-table-tbody > tr > td) { padding: 8px 8px; }
</style>

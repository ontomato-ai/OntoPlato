<script setup>
import { computed, onBeforeUnmount, ref } from 'vue'
import { message } from 'ant-design-vue'
import { FileTextOutlined, PlayCircleOutlined, EyeOutlined, UploadOutlined } from '@ant-design/icons-vue'
import api from '@/api'
import { useProjectStore } from '@/stores/project'

const projectStore = useProjectStore()
const currentProjectId = computed(() => projectStore.currentProjectId)

const mqlText = ref('')
const previewing = ref(false)
const executing = ref(false)
const preview = ref(null)
const result = ref(null)
const error = ref('')
const progress = ref(0)
let pollTimer = null

const stageLabels = {
  namespace: '建命名空间',
  class: '建对象',
  alter: '补列/改结构',
  edge: '建关系类型',
  object: '对象数据',
  relation: '关系数据',
  other: '其他语句',
}

function onUpload(e) {
  const file = e.target?.files?.[0] || e?.file
  if (!file) return
  const reader = new FileReader()
  reader.onload = () => {
    mqlText.value = String(reader.result || '')
    message.success(`已读取文件：${file.name}`)
  }
  reader.readAsText(file)
  if (e?.target) e.target.value = ''
}

async function doPreview() {
  if (!mqlText.value.trim()) { message.warning('请先粘贴或上传 MQL 内容'); return }
  if (!currentProjectId.value) { message.error('缺少项目信息'); return }
  previewing.value = true
  preview.value = null
  result.value = null
  error.value = ''
  try {
    const res = await api.application.mqlImportPreview(currentProjectId.value, { mql_text: mqlText.value })
    preview.value = res?.data || res
  } catch (e) {
    error.value = e?.response?.data?.detail || e?.message || 'MQL 解析失败'
    message.error(error.value)
  } finally {
    previewing.value = false
  }
}

async function doExecute() {
  if (!mqlText.value.trim()) { message.warning('请先粘贴或上传 MQL 内容'); return }
  if (!currentProjectId.value) { message.error('缺少项目信息'); return }
  executing.value = true
  result.value = null
  error.value = ''
  progress.value = 0
  try {
    const res = await api.application.mqlImportExecute(currentProjectId.value, {
      mql_text: mqlText.value,
    })
    const recordId = res?.data?.record_id || res?.record_id
    if (!recordId) { message.error('未获取到导入任务 ID'); return }
    message.success(`MQL 导入任务已创建（${res?.data?.statement_count ?? ''} 条），正在后台执行…`)
    startPolling(recordId)
  } catch (e) {
    error.value = e?.response?.data?.detail || e?.message || 'MQL 导入失败'
    message.error(error.value)
    executing.value = false
  }
}

function startPolling(recordId) {
  stopPolling()
  const poll = async () => {
    try {
      const res = await api.application.mqlImportRecord(currentProjectId.value, recordId)
      const rec = res?.data || res
      progress.value = rec?.progress_percent ?? 0
      if (rec?.status === 'completed' || rec?.status === 'failed') {
        stopPolling()
        executing.value = false
        result.value = { ...rec, ...(rec.result || {}) }
        if (rec.status === 'completed') {
          message.success(`MQL 导入完成：成功 ${result.value.succeeded ?? 0} 条，失败 ${result.value.failed ?? 0} 条`)
        } else {
          message.error(rec?.error_message || 'MQL 导入执行失败')
        }
      }
    } catch (e) {
      stopPolling()
      executing.value = false
      error.value = e?.response?.data?.detail || e?.message || '查询导入状态失败'
      message.error(error.value)
    }
  }
  pollTimer = setInterval(poll, 2000)
  poll()
}

function stopPolling() {
  if (pollTimer) { clearInterval(pollTimer); pollTimer = null }
}

onBeforeUnmount(stopPolling)
</script>

<template>
  <div class="mql-import">
    <section class="mql-import-card">
      <header>
        <div>
          <h2>MQL 导入（代执行）</h2>
          <p>粘贴或上传任意零散 MQL 语句，系统会按「先结构后数据」的顺序代执行到 ONN/M3，不关心文件组织格式。大文件导入支持断点续传。</p>
        </div>
      </header>

      <div class="mql-import-input">
        <a-textarea
          v-model:value="mqlText"
          :rows="14"
          placeholder="在此粘贴 MQL 语句，例如：&#10;create class if not exists /sales() ...;&#10;create class if not exists /sales/customer(...) ...;&#10;insert into /sales/customer(...) values(...);"
          class="mql-import-textarea"
        />
        <div class="mql-import-toolbar">
          <a-upload :show-upload-list="false" :before-upload="() => false" @change="onUpload">
            <a-button size="small"><UploadOutlined /> 上传 .mql 文件</a-button>
          </a-upload>
        </div>
      </div>

      <div class="mql-import-actions">
        <a-button size="small" :loading="previewing" @click="doPreview"><EyeOutlined /> 预检（解析统计）</a-button>
        <a-button type="primary" :loading="executing" @click="doExecute"><PlayCircleOutlined /> 执行导入</a-button>
      </div>

      <a-alert v-if="error" type="error" show-icon class="mql-import-error" :message="error" />

      <a-progress v-if="executing" :percent="progress" size="small" status="active" class="mql-import-progress" />

      <section v-if="preview" class="mql-import-preview">
        <h3>预检结果</h3>
        <p>共 <strong>{{ preview.statement_count }}</strong> 条语句，执行顺序：</p>
        <div class="mql-import-stages">
          <span v-for="(count, stage) in preview.stage_summary" :key="stage" class="mql-import-stage">
            {{ stageLabels[stage] || stage }}：{{ count }}
          </span>
        </div>
        <a-alert
          v-if="preview.readonly_statement_count"
          type="info"
          show-icon
          class="mql-import-readonly-tip"
          :message="`含 ${preview.readonly_statement_count} 条只读查询语句（select / match），执行不会产生写入效果。`"
        />
      </section>

      <section v-if="result" class="mql-import-result">
        <h3>执行结果</h3>
        <p>
          成功 <strong>{{ result.succeeded }}</strong> 条，失败 <strong>{{ result.failed }}</strong> 条（共 {{ result.total ?? result.statement_count }} 条）。
          <template v-if="result.timeout_recovered || result.timeout_unconfirmed">
            ；超时后确认成功 <strong>{{ result.timeout_recovered }}</strong> 条、未确认 <strong>{{ result.timeout_unconfirmed }}</strong> 条。
          </template>
        </p>
        <a-alert
          v-if="result.timeout_unconfirmed"
          type="warning"
          show-icon
          class="mql-import-readonly-tip"
          message="存在多次超时未确认的语句，M3 后台可能仍在导入，请稍后回读 M3 核对数据是否已写入。"
        />
        <div v-if="result.errors && result.errors.length" class="mql-import-errors">
          <div v-for="(err, idx) in result.errors" :key="idx" class="mql-import-error-row">
            <code>{{ err.statement }}</code>
            <span class="mql-import-error-text">{{ err.error }}</span>
          </div>
        </div>
      </section>
    </section>
  </div>
</template>

<style scoped>
.mql-import {
  padding: 0;
  max-width: 1080px;
  margin: 0 auto;
}
.mql-import-card {
  background: #fff;
  border: 1px solid #e2e8f0;
  border-radius: 10px;
  padding: 20px;
  display: grid;
  gap: 16px;
}
.mql-import-card header h2 { margin: 0 0 4px; font-size: 17px; }
.mql-import-card header p { margin: 0; color: #64748b; font-size: 13px; }
.mql-import-textarea { font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; font-size: 12px; }
.mql-import-toolbar { display: flex; align-items: center; gap: 12px; margin-top: 8px; }
.mql-import-actions { display: flex; gap: 8px; }
.mql-import-error { margin: 0; }
.mql-import-progress { margin: 0; }
.mql-import-preview h3, .mql-import-result h3 { margin: 0 0 8px; font-size: 14px; }
.mql-import-preview p, .mql-import-result p { margin: 0 0 8px; color: #475569; font-size: 13px; }
.mql-import-stages { display: flex; flex-wrap: wrap; gap: 8px; }
.mql-import-stage { padding: 2px 10px; border-radius: 999px; background: #f1f5f9; color: #475569; font-size: 12px; }
.mql-import-readonly-tip { margin-top: 10px; }
.mql-import-errors { display: grid; gap: 6px; margin-top: 8px; }
.mql-import-error-row { display: grid; gap: 2px; padding: 8px 10px; border: 1px solid #fee2e2; border-radius: 8px; background: #fef2f2; font-size: 12px; }
.mql-import-error-row code { font-family: ui-monospace, Menlo, Consolas, monospace; word-break: break-all; color: #334155; }
.mql-import-error-text { color: #b91c1c; }
</style>

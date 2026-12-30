<template>
  <a-modal
    :open="open"
    width="min(900px, calc(100vw - 48px))"
    :footer="null"
    :destroy-on-close="false"
    wrap-class-name="workbench-quality-history-modal"
    @update:open="$emit('update:open', $event)"
  >
    <template #title>
      <div class="quality-history-title">
        <strong>{{ $t('质量评估报告历史') }}</strong>
        <span>{{ datasourceName || $t('全部数据来源') }}</span>
      </div>
    </template>

    <div class="quality-history-body">
      <a-spin :spinning="loading">
        <div v-if="items.length" class="quality-history-list">
          <article
            v-for="report in items"
            :key="report.id || report.report_id"
            class="quality-history-row"
          >
            <div class="quality-history-main">
              <div class="quality-history-head">
                <strong>{{ report.overall_score != null ? $t('\u007b0\u007d 分', [Number(report.overall_score).toFixed(1)]) : $t('待综合评估') }}</strong>
                <a-tag :color="qualityLevelColor(report.quality_level)">{{ qualityLevelLabel(report.quality_level) }}</a-tag>
                <a-tag v-if="reportBlockingCount(report) > 0" color="red">{{ $t('阻断 \u007b0\u007d', [reportBlockingCount(report)]) }}</a-tag>
                <span class="quality-history-id">{{ report.report_id }}</span>
              </div>
              <p> {{ $t('问题 \u007b0\u007d 项 · 维度评分依据 \u007b1\u007d/6 · 完成 \u007b2\u007d', [reportIssueCount(report), authoritativeDimensionCount(report), formatTime(report.completed_at || report.created_at)]) }}
              </p>
            </div>
            <div class="quality-history-actions">
              <a-button
                v-if="reportQualityRunId(report)"
                type="primary"
                size="small"
                @click="$emit('open-result', report)"
              > {{ $t('查看结果') }} </a-button>
              <a-tooltip v-if="reportDownloadable(report)" :title="$t('下载报告')">
                <a-button type="text" shape="circle" size="small" :aria-label="$t('下载报告')" @click="downloadReport(report)">
                  <DownloadOutlined />
                </a-button>
              </a-tooltip>
            </div>
          </article>
        </div>
        <div v-else class="quality-history-empty">
          {{ loading ? $t('正在读取历史报告…') : $t('还没有历史质量评估报告。运行质量评估后，报告会保存在这里。') }}
        </div>
      </a-spin>
    </div>
  </a-modal>
</template>

<script setup>
import { message } from 'ant-design-vue'
import { DownloadOutlined } from '@ant-design/icons-vue'
import { downloadProtectedFile } from '@/utils/protectedDownload'
import { t } from '@/i18n'

defineProps({
  open: { type: Boolean, default: false },
  items: { type: Array, default: () => [] },
  loading: { type: Boolean, default: false },
  datasourceName: { type: String, default: '' },
})

defineEmits(['update:open', 'open-result'])

function reportQualityRunId(report = {}) {
  const reportData = report.report_data && typeof report.report_data === 'object' ? report.report_data : {}
  return String(reportData.quality_run_id || report.quality_run_id || '').trim()
}

function reportBlockingCount(report = {}) {
  const summary = report.summary && typeof report.summary === 'object' ? report.summary : {}
  return Number(summary.blocking_issue_count || 0)
}

function reportIssueCount(report = {}) {
  const summary = report.summary && typeof report.summary === 'object' ? report.summary : {}
  const issues = Array.isArray(report.issues) ? report.issues : []
  return Math.max(Number(summary.issue_count || 0), issues.length)
}

function authoritativeDimensionCount(report = {}) {
  const summary = report.summary && typeof report.summary === 'object' ? report.summary : {}
  return Number(summary.authoritative_dimension_count || 0)
}

function reportDownloadable(report = {}) {
  const artifacts = Array.isArray(report.artifacts) ? report.artifacts : []
  return artifacts.some(artifact => artifact?.download_url || artifact?.downloadUrl)
}

function qualityLevelLabel(value = '') {
  return ({
    excellent: t('优秀'),
    good: t('良好'),
    fair: t('一般'),
    poor: t('较差'),
    critical: t('严重'),
    unknown: t('未分级'),
  }[String(value || '').toLowerCase()] || String(value || '') || t('未分级'))
}

function qualityLevelColor(value = '') {
  return ({
    excellent: 'green',
    good: 'cyan',
    fair: 'gold',
    poor: 'orange',
    critical: 'red',
    unknown: 'default',
  }[String(value || '').toLowerCase()] || 'default')
}

function formatTime(value) {
  if (!value) return '-'
  const date = new Date(value)
  return Number.isNaN(date.getTime()) ? String(value) : date.toLocaleString('zh-CN', { hour12: false })
}

async function downloadReport(report = {}) {
  const artifacts = Array.isArray(report.artifacts) ? report.artifacts : []
  const artifact = artifacts.find(item => item?.download_url || item?.downloadUrl)
  if (!artifact) {
    message.warning(t('该报告没有可下载的文件'))
    return
  }
  try {
    await downloadProtectedFile(artifact, artifact.file_name || t('质量评估报告'))
  } catch (error) {
    message.error(error?.response?.data?.detail || error?.message || t('质量报告下载失败'))
  }
}
</script>

<style scoped>
.quality-history-title {
  min-width: 0;
  display: flex;
  align-items: baseline;
  gap: 10px;
}

.quality-history-title strong {
  color: #0f172a;
  font-size: 16px;
}

.quality-history-title span {
  color: #64748b;
  font-size: 12px;
  font-weight: 400;
}

.quality-history-body {
  min-height: 300px;
  max-height: calc(88vh - 120px);
  overflow: auto;
}

.quality-history-list {
  display: grid;
  gap: 8px;
}

.quality-history-row {
  display: grid;
  grid-template-columns: minmax(0, 1fr) auto;
  align-items: center;
  gap: 10px 14px;
  padding: 10px 12px;
  border: 1px solid #e2e8f0;
  border-radius: 6px;
  background: #fff;
}

.quality-history-main {
  min-width: 0;
  display: grid;
  gap: 4px;
}

.quality-history-head {
  min-width: 0;
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 6px;
}

.quality-history-head strong {
  color: #0f172a;
  font-size: 14px;
}

.quality-history-id {
  overflow: hidden;
  color: #94a3b8;
  font-size: 10px;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.quality-history-main p {
  margin: 0;
  color: #64748b;
  font-size: 12px;
}

.quality-history-actions {
  display: flex;
  align-items: center;
  gap: 6px;
}

.quality-history-empty {
  display: grid;
  min-height: 220px;
  place-items: center;
  color: #64748b;
  font-size: 12px;
}
</style>

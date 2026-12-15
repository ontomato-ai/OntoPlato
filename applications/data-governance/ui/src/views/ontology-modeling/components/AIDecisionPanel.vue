<script setup>
import { computed } from 'vue'
import { message } from 'ant-design-vue'
import { t } from '@/i18n'

const props = defineProps({
  visible: {
    type: Boolean,
    default: false,
  },
  decisions: {
    type: Array,
    default: () => [],
  },
})

const emit = defineEmits(['update:visible', 'accept', 'reject', 'modify', 'acceptAll', 'rejectAll'])

// 待处理决策数量
const pendingCount = computed(() => {
  return props.decisions.filter(d => d.status === 'pending').length
})

// 决策类型颜色
function getDecisionTypeColor(type) {
  const colors = {
    merge: 'blue',
    split: 'orange',
    transform: 'purple',
    relation: 'green',
  }
  return colors[type] || 'default'
}

// 决策类型文本
function getDecisionTypeText(type) {
  const texts = {
    merge: t('合并'),
    split: t('拆分'),
    transform: t('转换'),
    relation: '关系',
  }
  return texts[type] || type
}

// 置信度颜色
function getConfidenceColor(confidence) {
  if (confidence >= 0.9) return '#52c41a'
  if (confidence >= 0.7) return '#1890ff'
  if (confidence >= 0.5) return '#faad14'
  return '#ff4d4f'
}

// 格式化 JSON
function formatJSON(obj) {
  if (!obj) return ''
  try {
    return JSON.stringify(obj, null, 2)
  } catch (e) {
    return String(obj)
  }
}

// 采纳决策
function acceptDecision(decision) {
  emit('accept', decision)
  message.success(t('已采纳决策'))
}

// 修改决策
function modifyDecision(decision) {
  emit('modify', decision)
}

// 拒绝决策
function rejectDecision(decision) {
  emit('reject', decision)
  message.warning(t('已拒绝决策'))
}

// 全部采纳
function acceptAll() {
  emit('acceptAll')
  message.success(t('已采纳所有决策'))
}

// 全部拒绝
function rejectAll() {
  emit('rejectAll')
  message.warning(t('已拒绝所有决策'))
}

// 关闭面板
function handleClose() {
  emit('update:visible', false)
}
</script>

<template>
  <a-modal
    :open="visible"
    :title="$t('AI 建模决策')"
    width="900px"
    :footer="null"
    @cancel="handleClose"
  >
    <div class="ai-decision-panel">
      <!-- 头部操作 -->
      <div class="panel-header">
        <div class="header-info">
          <span class="decision-count">{{ $t('共 \u007b0\u007d 个决策', [decisions.length]) }}</span>
          <span class="pending-count">{{ $t('待处理 \u007b0\u007d', [pendingCount]) }}</span>
        </div>
        <a-space>
          <a-button
            :disabled="pendingCount === 0"
            @click="acceptAll"
          > {{ $t('全部采纳') }} </a-button>
          <a-button
            danger
            :disabled="pendingCount === 0"
            @click="rejectAll"
          > {{ $t('全部拒绝') }} </a-button>
        </a-space>
      </div>

      <!-- 决策列表 -->
      <div class="decision-list">
        <a-empty
          v-if="decisions.length === 0"
          :description="$t('暂无决策')"
        />
        
        <a-card
          v-for="decision in decisions"
          :key="decision.id"
          class="decision-card"
          :class="{ 'decision-accepted': decision.status === 'accepted', 'decision-rejected': decision.status === 'rejected' }"
        >
          <!-- 决策头部 -->
          <div class="decision-header">
            <a-tag :color="getDecisionTypeColor(decision.type)">
              {{ getDecisionTypeText(decision.type) }}
            </a-tag>
            <span class="decision-title">{{ decision.title }}</span>
            <a-tag
              v-if="decision.status === 'accepted'"
              color="success"
            > {{ $t('已采纳') }} </a-tag>
            <a-tag
              v-if="decision.status === 'rejected'"
              color="error"
            > {{ $t('已拒绝') }} </a-tag>
          </div>

          <!-- 决策理由 -->
          <div class="decision-reason">
            <strong>{{ $t('理由：') }}</strong>{{ decision.reason }}
          </div>

          <!-- 置信度 -->
          <div class="decision-confidence">
            <strong>{{ $t('置信度：') }}</strong>
            <a-progress
              :percent="decision.confidence * 100"
              :stroke-color="getConfidenceColor(decision.confidence)"
              size="small"
              :show-info="true"
            />
          </div>

          <!-- 变更对比 -->
          <div class="decision-diff">
            <a-row :gutter="16">
              <a-col :span="12">
                <div class="diff-section">
                  <h4>{{ $t('变更前') }}</h4>
                  <pre class="diff-content">{{ formatJSON(decision.before) }}</pre>
                </div>
              </a-col>
              <a-col :span="12">
                <div class="diff-section">
                  <h4>{{ $t('变更后') }}</h4>
                  <pre class="diff-content">{{ formatJSON(decision.after) }}</pre>
                </div>
              </a-col>
            </a-row>
          </div>

          <!-- 操作按钮 -->
          <div
            v-if="decision.status === 'pending'"
            class="decision-actions"
          >
            <a-space>
              <a-button
                type="primary"
                @click="acceptDecision(decision)"
              > {{ $t('采纳') }} </a-button>
              <a-button @click="modifyDecision(decision)"> {{ $t('修改') }} </a-button>
              <a-button
                danger
                @click="rejectDecision(decision)"
              > {{ $t('拒绝') }} </a-button>
            </a-space>
          </div>
        </a-card>
      </div>
    </div>
  </a-modal>
</template>

<style scoped>
.ai-decision-panel {
  max-height: 70vh;
  overflow-y: auto;
}

.panel-header {
  display: flex;
  justify-content: space-between;
  align-items: center;
  margin-bottom: 16px;
  padding-bottom: 16px;
  border-bottom: 1px solid #f0f0f0;
}

.header-info {
  display: flex;
  gap: 16px;
  font-size: 14px;
}

.decision-count {
  color: #333;
  font-weight: 500;
}

.pending-count {
  color: #1890ff;
}

.decision-list {
  display: flex;
  flex-direction: column;
  gap: 16px;
}

.decision-card {
  border-radius: 8px;
  transition: all 0.3s;
}

.decision-card:hover {
  box-shadow: 0 2px 8px rgba(0, 0, 0, 0.1);
}

.decision-accepted {
  border-color: #52c41a;
  background: #f6ffed;
}

.decision-rejected {
  border-color: #ff4d4f;
  background: #fff1f0;
}

.decision-header {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-bottom: 12px;
}

.decision-title {
  flex: 1;
  font-size: 16px;
  font-weight: 500;
  color: #333;
}

.decision-reason {
  margin-bottom: 12px;
  font-size: 14px;
  color: #666;
  line-height: 1.6;
}

.decision-confidence {
  margin-bottom: 16px;
}

.decision-diff {
  margin-bottom: 16px;
}

.diff-section h4 {
  margin: 0 0 8px;
  font-size: 14px;
  font-weight: 500;
  color: #333;
}

.diff-content {
  padding: 12px;
  background: #f5f5f5;
  border-radius: 4px;
  font-size: 12px;
  line-height: 1.5;
  max-height: 200px;
  overflow-y: auto;
  margin: 0;
}

.decision-actions {
  display: flex;
  justify-content: flex-end;
  padding-top: 12px;
  border-top: 1px solid #f0f0f0;
}
</style>

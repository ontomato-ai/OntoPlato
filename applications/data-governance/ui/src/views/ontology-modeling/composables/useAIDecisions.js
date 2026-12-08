/**
 * useAIDecisions - AI 决策管理 composable
 * 
 * 功能：
 * 1. 管理 AI 建模决策列表
 * 2. 支持采纳/修改/拒绝决策
 * 3. 批量操作
 * 4. 将采纳的决策应用到本体模型
 */

import { ref, computed } from 'vue'
import { message } from 'ant-design-vue'
import api from '@/api'
import { t } from '@/i18n'


export function useAIDecisions() {
  // 决策列表
  const decisions = ref([])
  // 决策面板可见性
  const decisionPanelVisible = ref(false)
  // 加载状态
  const loading = ref(false)

  /**
   * 从建模任务中加载决策
   */
  async function loadDecisions(taskId) {
    if (!taskId) return

    loading.value = true
    try {
      const response = await api.ontology.getModelingStatus(taskId)
      const task = response.data || response

      // 从任务结果中提取决策
      const taskDecisions = task.decisions || task.ai_decisions || []
      decisions.value = taskDecisions.map((d, i) => ({
        id: d.id || `decision_${i}`,
        type: d.type || 'transform',
        title: d.title || d.description || t('未命名决策'),
        reason: d.reason || d.rationale || t('无说明'),
        confidence: d.confidence || 0.8,
        before: d.before || null,
        after: d.after || null,
        status: d.status || 'pending',
      }))

      if (decisions.value.length > 0) {
        decisionPanelVisible.value = true
      }
    } catch (error) {
      console.error('Failed to load decisions:', error)
    } finally {
      loading.value = false
    }
  }

  /**
   * 采纳单个决策
   */
  function acceptDecision(decision) {
    const idx = decisions.value.findIndex(d => d.id === decision.id)
    if (idx !== -1) {
      decisions.value[idx].status = 'accepted'
    }
  }

  /**
   * 拒绝单个决策
   */
  function rejectDecision(decision) {
    const idx = decisions.value.findIndex(d => d.id === decision.id)
    if (idx !== -1) {
      decisions.value[idx].status = 'rejected'
    }
  }

  /**
   * 修改决策
   */
  function modifyDecision(decision) {
    // 标记为 modified，后续可弹出编辑弹窗
    const idx = decisions.value.findIndex(d => d.id === decision.id)
    if (idx !== -1) {
      decisions.value[idx].status = 'modified'
    }
    message.info(t('已标记为修改，请在本体中手动调整'))
  }

  /**
   * 全部采纳
   */
  function acceptAll() {
    decisions.value.forEach(d => {
      if (d.status === 'pending') {
        d.status = 'accepted'
      }
    })
  }

  /**
   * 全部拒绝
   */
  function rejectAll() {
    decisions.value.forEach(d => {
      if (d.status === 'pending') {
        d.status = 'rejected'
      }
    })
  }

  /**
   * 应用已采纳的决策到本体模型
   */
  async function applyAcceptedDecisions(ontologyId) {
    const accepted = decisions.value.filter(d => d.status === 'accepted')
    if (accepted.length === 0) {
      message.info(t('没有已采纳的决策'))
      return
    }

    try {
      // 将采纳的决策发送到后端应用
      await api.ontology.applyDecisions(ontologyId, {
        decisions: accepted.map(d => ({
          id: d.id,
          type: d.type,
          after: d.after,
        })),
      })
      message.success(t('已应用 {0} 个决策', [accepted.length]))
    } catch (error) {
      console.error('Failed to apply decisions:', error)
      message.error(t('应用决策失败'))
    }
  }

  // 计算属性：待处理决策数
  const pendingCount = computed(() => {
    return decisions.value.filter(d => d.status === 'pending').length
  })

  // 计算属性：已采纳决策数
  const acceptedCount = computed(() => {
    return decisions.value.filter(d => d.status === 'accepted').length
  })

  // 计算属性：已拒绝决策数
  const rejectedCount = computed(() => {
    return decisions.value.filter(d => d.status === 'rejected').length
  })

  return {
    decisions,
    decisionPanelVisible,
    loading,
    pendingCount,
    acceptedCount,
    rejectedCount,
    loadDecisions,
    acceptDecision,
    rejectDecision,
    modifyDecision,
    acceptAll,
    rejectAll,
    applyAcceptedDecisions,
  }
}

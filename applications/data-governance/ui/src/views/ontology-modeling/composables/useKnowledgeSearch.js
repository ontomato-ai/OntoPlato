/**
 * 知识搜索 composable
 * 管理知识库搜索和应用逻辑
 */
import { ref } from 'vue'
import { message } from 'ant-design-vue'
import api from '@/api'
import { t } from '@/i18n'


export function useKnowledgeSearch(currentProjectId) {
  const knowledgeSearchQuery = ref('')
  const knowledgeSearchResults = ref([])
  const searchingKnowledge = ref(false)
  const applyingKnowledgeKey = ref('')
  const knowledgeSearchInputRef = ref(null)
  const lastAppliedKnowledge = ref(null)
  const recentAppliedKnowledge = ref([])
  const highlightedAppliedNodeId = ref('')
  const highlightedAppliedToken = ref(0)
  const highlightedAppliedRelationKey = ref('')
  const highlightedAppliedConstraintKey = ref('')

  // 搜索知识
  async function searchKnowledge() {
    if (!knowledgeSearchQuery.value.trim()) {
      knowledgeSearchResults.value = []
      return
    }

    if (!currentProjectId.value) {
      message.error(t('缺少项目信息'))
      return
    }

    try {
      searchingKnowledge.value = true
      const response = await api.get('/api/v1/knowledge/search', {
        params: {
          project_id: currentProjectId.value,
          query: knowledgeSearchQuery.value.trim(),
          limit: 10
        }
      })

      knowledgeSearchResults.value = response.data.data || []
    } catch (error) {
      console.error('Failed to search knowledge:', error)
      message.error(t('知识搜索失败'))
      knowledgeSearchResults.value = []
    } finally {
      searchingKnowledge.value = false
    }
  }

  // 应用知识到建模
  async function applyKnowledgeToModeling(knowledge) {
    if (!currentProjectId.value) {
      message.error(t('缺少项目信息'))
      return
    }

    try {
      applyingKnowledgeKey.value = knowledge.id || knowledge.key

      const response = await api.post('/api/v1/knowledge/apply', {
        project_id: currentProjectId.value,
        knowledge_id: knowledge.id,
        knowledge_type: knowledge.type,
        target: 'ontology_modeling'
      })

      const appliedData = response.data.data

      // 记录应用的知识
      lastAppliedKnowledge.value = {
        ...knowledge,
        appliedAt: new Date().toISOString(),
        appliedData
      }

      // 添加到最近应用列表
      recentAppliedKnowledge.value.unshift(lastAppliedKnowledge.value)
      if (recentAppliedKnowledge.value.length > 10) {
        recentAppliedKnowledge.value = recentAppliedKnowledge.value.slice(0, 10)
      }

      // 高亮应用的内容
      if (appliedData.node_id) {
        highlightedAppliedNodeId.value = appliedData.node_id
        highlightedAppliedToken.value = Date.now()

        // 3秒后清除高亮
        setTimeout(() => {
          if (highlightedAppliedToken.value === Date.now() - 3000) {
            highlightedAppliedNodeId.value = ''
          }
        }, 3000)
      }

      if (appliedData.relation_key) {
        highlightedAppliedRelationKey.value = appliedData.relation_key
        setTimeout(() => {
          highlightedAppliedRelationKey.value = ''
        }, 3000)
      }

      if (appliedData.constraint_key) {
        highlightedAppliedConstraintKey.value = appliedData.constraint_key
        setTimeout(() => {
          highlightedAppliedConstraintKey.value = ''
        }, 3000)
      }

      message.success(t('知识应用成功'))
      return appliedData
    } catch (error) {
      console.error('Failed to apply knowledge to modeling:', error)
      message.error(t('应用知识失败'))
      return null
    } finally {
      applyingKnowledgeKey.value = ''
    }
  }

  // 清空搜索结果
  function clearKnowledgeSearch() {
    knowledgeSearchQuery.value = ''
    knowledgeSearchResults.value = []
  }

  // 聚焦搜索输入框
  function focusKnowledgeSearchInput() {
    if (knowledgeSearchInputRef.value) {
      knowledgeSearchInputRef.value.focus()
    }
  }

  return {
    // 状态
    knowledgeSearchQuery,
    knowledgeSearchResults,
    searchingKnowledge,
    applyingKnowledgeKey,
    knowledgeSearchInputRef,
    lastAppliedKnowledge,
    recentAppliedKnowledge,
    highlightedAppliedNodeId,
    highlightedAppliedToken,
    highlightedAppliedRelationKey,
    highlightedAppliedConstraintKey,

    // 方法
    searchKnowledge,
    applyKnowledgeToModeling,
    clearKnowledgeSearch,
    focusKnowledgeSearchInput
  }
}

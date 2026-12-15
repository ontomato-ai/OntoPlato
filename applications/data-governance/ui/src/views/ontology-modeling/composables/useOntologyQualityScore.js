/**
 * 本体质量评分 Composable
 * 调用后端 ontology_checker 获取真实质量评分
 * 支持从 OntologyValidationReport 表读取完整数据（含 AI 推理、checker 详情）
 */
import { ref, computed, watch } from 'vue'
import api from '@/api'
import { t } from '@/i18n'


export function useOntologyQualityScore(currentProjectId, currentOntologyId) {
  const qualityData = ref(null)
  const loading = ref(false)
  const error = ref(null)
  
  // 基础计算属性
  const qualityScore = computed(() => qualityData.value?.quality_score || 0)
  const passedPrinciples = computed(() => qualityData.value?.passed_principles || 0)
  const totalPrinciples = computed(() => qualityData.value?.scored_principles ?? qualityData.value?.total_principles ?? 12)
  const qualityLevel = computed(() => qualityData.value?.quality_level || 'unknown')
  const qualityDesc = computed(() => qualityData.value?.quality_desc || t('未评估'))
  const issues = computed(() => qualityData.value?.issues || [])
  const warnings = computed(() => qualityData.value?.warnings || [])
  
  // 增强字段（来自 OntologyValidationReport）
  const aiReasoning = computed(() => qualityData.value?.ai_reasoning || '')
  const suggestions = computed(() => qualityData.value?.suggestions || [])
  const checkerResults = computed(() => qualityData.value?.checker_results || [])
  const dataSource = computed(() => qualityData.value?.source || 'unknown')
  
  // 获取质量评分
  async function fetchQualityScore() {
    if (!currentProjectId.value || !currentOntologyId.value) {
      return
    }
    
    loading.value = true
    error.value = null
    
    try {
      const response = await api.ontology.getQualityScore(
        currentOntologyId.value,
        currentProjectId.value
      )
      
      if (response.success) {
        qualityData.value = response.data
      } else {
        error.value = response.message || t('获取质量评分失败')
      }
    } catch (err) {
      console.error('Failed to fetch quality score:', err)
      error.value = err.message || t('网络错误')
    } finally {
      loading.value = false
    }
  }
  
  // 监听本体变化时重新获取
  watch(currentOntologyId, (newId) => {
    if (newId) {
      fetchQualityScore()
    }
  }, { immediate: true })
  
  return {
    qualityScore,
    passedPrinciples,
    totalPrinciples,
    qualityLevel,
    qualityDesc,
    issues,
    warnings,
    aiReasoning,
    suggestions,
    checkerResults,
    dataSource,
    loading,
    error,
    fetchQualityScore,
  }
}

/**
 * 自动保存 composable
 * 管理本体模型的自动保存逻辑
 */
import { ref, watch, onUnmounted } from 'vue'
import { message } from 'ant-design-vue'
import { t } from '@/i18n'


export function useAutoSave(currentProjectId, currentOntologyId, ontologyData) {
  const autoSavingDraft = ref(false)
  const autoSaveDraftAt = ref('')
  let autoSaveTimer = null
  let lastAutoSavedSignature = ''

  // 生成本体数据签名（用于检测变化）
  function generateOntologySignature(data) {
    if (!data) return ''
    try {
      return JSON.stringify({
        classes: data.classes?.length || 0,
        relationships: data.relationships?.length || 0,
        constraints: data.constraints?.length || 0,
        domains: data.domains?.length || 0,
        classNames: (data.classes || []).map(c => c.class_name).sort().join(','),
        relationKeys: (data.relationships || []).map(r => `${r.from_class}-${r.to_class}`).sort().join(',')
      })
    } catch (error) {
      console.error('Failed to generate signature:', error)
      return ''
    }
  }

  // 执行自动保存
  async function performAutoSave() {
    if (!currentProjectId.value || !currentOntologyId.value) {
      return
    }

    const currentSignature = generateOntologySignature(ontologyData.value)

    // 如果数据没有变化，跳过保存
    if (currentSignature === lastAutoSavedSignature) {
      return
    }

    try {
      autoSavingDraft.value = true

      lastAutoSavedSignature = currentSignature
      autoSaveDraftAt.value = new Date().toLocaleTimeString('zh-CN', {
        hour: '2-digit',
        minute: '2-digit',
        second: '2-digit'
      })

      console.log('Structured ontology edits are persisted by their own APIs at:', autoSaveDraftAt.value)
    } catch (error) {
      console.error('Auto-save failed:', error)
      // 自动保存失败不显示错误提示，避免打扰用户
    } finally {
      autoSavingDraft.value = false
    }
  }

  // 启动自动保存定时器
  function startAutoSave(intervalMs = 60000) {
    stopAutoSave()

    autoSaveTimer = setInterval(() => {
      performAutoSave()
    }, intervalMs)

    console.log('Auto-save started with interval:', intervalMs, 'ms')
  }

  // 停止自动保存定时器
  function stopAutoSave() {
    if (autoSaveTimer) {
      clearInterval(autoSaveTimer)
      autoSaveTimer = null
      console.log('Auto-save stopped')
    }
  }

  // 手动触发保存
  async function manualSave() {
    if (!currentProjectId.value || !currentOntologyId.value) {
      message.error(t('缺少项目或本体信息'))
      return false
    }

    try {
      autoSavingDraft.value = true

      lastAutoSavedSignature = generateOntologySignature(ontologyData.value)
      autoSaveDraftAt.value = new Date().toLocaleTimeString('zh-CN', {
        hour: '2-digit',
        minute: '2-digit',
        second: '2-digit'
      })

      message.success(t('结构化本体已由编辑操作实时保存'))
      return true
    } catch (error) {
      console.error('Manual save failed:', error)
      message.error(error.response?.data?.detail || t('保存失败'))
      return false
    } finally {
      autoSavingDraft.value = false
    }
  }

  // 监听本体数据变化，重置自动保存签名
  watch(
    () => ontologyData.value,
    () => {
      // 数据变化时，下次自动保存会检测到变化
    },
    { deep: true }
  )

  // 组件卸载时清理定时器
  onUnmounted(() => {
    stopAutoSave()
  })

  return {
    autoSavingDraft,
    autoSaveDraftAt,
    startAutoSave,
    stopAutoSave,
    performAutoSave,
    manualSave
  }
}

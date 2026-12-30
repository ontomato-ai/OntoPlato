import { ref } from 'vue'
import api from '@/api'
import { isActiveWorkbenchChange } from './workbenchChangeState'
import { t } from '@/i18n'


/**
 * 项目级「变更待办」共享状态：
 * - 项目顶部栏（变更待办入口徽标）与工作台（变更待办中心）共用计数来源；
 * - 计数来自数据来源变更列表接口（结构变更提案 + 数据变更批次），按待处理过滤；
 * - 按项目做内存缓存与并发合并，避免重复请求。
 */
export const changeTodoSummary = ref({
  count: 0,
  loading: false,
  error: '',
})

let changeTodoCacheKey = ''
let changeTodoInflight = null

export async function loadChangeTodoBadge(projectId) {
  const pid = Number(projectId || 0)
  if (!pid) {
    changeTodoSummary.value = { count: 0, loading: false, error: t('缺少项目') }
    return
  }
  const cacheKey = String(pid)
  if (changeTodoCacheKey === cacheKey) return
  if (changeTodoInflight?.key === cacheKey) return changeTodoInflight.promise
  changeTodoSummary.value = { ...changeTodoSummary.value, loading: true, error: '' }
  const promise = (async () => {
    try {
      const response = await api.dataAccess.listChanges({ project_id: pid })
      const rows = response?.changes || response?.data?.changes || (Array.isArray(response) ? response : [])
      const activeCount = rows.filter(isActiveWorkbenchChange).length
      changeTodoSummary.value = { count: activeCount, loading: false, error: '' }
      changeTodoCacheKey = cacheKey
    } catch (error) {
      changeTodoSummary.value = {
        ...changeTodoSummary.value,
        loading: false,
        error: error?.message || t('变更待办计数加载失败'),
      }
    } finally {
      changeTodoInflight = null
    }
  })()
  changeTodoInflight = { key: cacheKey, promise }
  return promise
}

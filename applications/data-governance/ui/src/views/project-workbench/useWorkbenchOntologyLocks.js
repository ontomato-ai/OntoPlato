/**
 * 工作台「本体锁定」状态与动作（口径见 docs/architecture/2026-10-01-本体锁定与写门禁口径.md）。
 *
 * 这里只有加锁 / 解锁 / 读清单三个确定性调用；**没有**任何 AI 侧入口
 * （Harness 不注册解锁工具，AI 无权解锁，所以"AI 改不了被锁内容"这条约束靠后端门禁成立）。
 */
import { ref } from 'vue'
import { message } from 'ant-design-vue'
import api from '@/api'
import { t } from '@/i18n'


export function useWorkbenchOntologyLocks({ resolveProjectId, resolveOntologyId } = {}) {
  const ontologyLocks = ref([])
  const ontologyLocksLoading = ref(false)

  function currentScope(projectIdArg = null, ontologyIdArg = null) {
    const projectId = Number(projectIdArg || (typeof resolveProjectId === 'function' ? resolveProjectId() : 0))
    const ontologyId = Number(ontologyIdArg || (typeof resolveOntologyId === 'function' ? resolveOntologyId() : 0))
    return { projectId, ontologyId }
  }

  async function loadOntologyLocks(projectIdArg = null, ontologyIdArg = null) {
    const { projectId, ontologyId } = currentScope(projectIdArg, ontologyIdArg)
    if (!projectId || !ontologyId) {
      ontologyLocks.value = []
      return []
    }
    ontologyLocksLoading.value = true
    try {
      const response = await api.ontology.listLocks(projectId, ontologyId)
      // `utils/request` 的响应拦截器已经把 BaseResponse 的 data 解包，返回的就是
      // { locks, lock_count }；这里兼容两种形状，避免"接口有数据但 UI 说没锁"。
      const locks = response?.locks ?? response?.data?.locks
      ontologyLocks.value = Array.isArray(locks) ? locks : []
    } catch (error) {
      // 清单读不到不等于"没有锁"：保留上一次结果，避免 UI 误显示为未锁定。
      console.error('Failed to load ontology locks:', error)
    } finally {
      ontologyLocksLoading.value = false
    }
    return ontologyLocks.value
  }

  async function lockOntologyTargets(targets = [], options = {}) {
    const { projectId, ontologyId } = currentScope()
    const list = (targets || [])
      .map(item => ({ target_type: String(item?.target_type || ''), target_key: String(item?.target_key || '') }))
      .filter(item => item.target_type && item.target_key)
    if (!projectId || !ontologyId) {
      message.warning(t('请先完成本体建模，再锁定模型内容'))
      return false
    }
    if (!list.length) {
      message.warning(t('请先选择要锁定的本体内容'))
      return false
    }
    try {
      const response = await api.ontology.lockTargets(projectId, ontologyId, {
        targets: list,
        reason: String(options.reason || '').trim() || null,
        cascade: options.cascade !== false,
        allow_extend: Boolean(options.allow_extend),
      })
      message.success(response?.message || t('已锁定 {0} 项', [Number(response?.locked_count ?? list.length)]))
      await loadOntologyLocks()
      return true
    } catch (error) {
      message.error(error?.message || t('锁定失败'))
      return false
    }
  }

  async function unlockOntologyTargets(targets = []) {
    const { projectId, ontologyId } = currentScope()
    const list = (targets || [])
      .map(item => ({ target_type: String(item?.target_type || ''), target_key: String(item?.target_key || '') }))
      .filter(item => item.target_type && item.target_key)
    if (!projectId || !ontologyId || !list.length) return false
    try {
      const response = await api.ontology.unlockTargets(projectId, ontologyId, { targets: list })
      const blocked = response?.blocked || response?.data?.blocked || []
      if (blocked.length) {
        message.warning(response?.message || t('{0} 项因上级仍处于锁定状态未解锁', [blocked.length]))
      } else {
        message.success(response?.message || t('已解锁 {0} 项', [Number(response?.unlocked_count ?? list.length)]))
      }
      await loadOntologyLocks()
      return true
    } catch (error) {
      message.error(error?.message || t('解锁失败'))
      return false
    }
  }

  return {
    ontologyLocks,
    ontologyLocksLoading,
    loadOntologyLocks,
    lockOntologyTargets,
    unlockOntologyTargets,
  }
}

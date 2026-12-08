import { t } from '@/i18n'
import { formatAppDateTime } from '../../utils/time.js'

// undefined：没有当前本体的权威结果，保留缓存；null：服务端明确没有仍生效的回退。
export function readLifecycleRollback(summary, ontologyId) {
  if (!ontologyId || Number(summary?.ontology_id) !== Number(ontologyId)) return undefined
  const rollback = summary.latest_rollback
  if (rollback === null) return null
  return ontologyRollbackState(rollback) ? rollback : undefined
}

// 比较对象是当前模型结构和回退检查点，不是候选版、正式版本，也不是修改时间。
export function ontologyRollbackState(rollback) {
  if (!rollback?.checkpoint_id && !rollback?.source_version) return null
  if (rollback.matches_working_copy === true) return 'restored'
  if (rollback.matches_working_copy === false) return 'modified'
  return 'uncompared'
}

export function describeOntologyRollback(rollback) {
  const state = ontologyRollbackState(rollback)
  if (!state) return null
  const time = formatAppDateTime(rollback.rolled_back_at, { year: 'numeric' })
  const version = rollback.source_version || t('未知版本')
  const origin = time ? t('草稿于 {0} 回退到 {1}。', [time, version]) : t('草稿回退到 {0}。', [version])
  const [label, comparison] = state === 'restored'
    ? [t('已回退'), t('当前模型结构与回退时一致。')]
    : state === 'modified'
      ? [t('回退后已修改'), t('当前模型结构与回退时不同。')]
      : [t('有回退记录'), t('尚未确认当前模型结构是否与回退时一致。')]
  return { label, hint: t('{0}{1} 回退只影响草稿，不改变正式发布版本。', [origin, comparison]) }
}

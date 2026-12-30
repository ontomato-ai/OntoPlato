import { t } from '@/i18n'

export function evidenceInventory(report) {
  const facts = report.source_inventory?.contract === 'ontology-source-inventory/v1' ? report.source_inventory : null
  if (!facts) return { detail: t('尚未取得本体范围内的统计'), facts: [], items: [], status: t('未取数') }
  const tables = facts.tables || []
  const items = [
    { label: t('已定位源表'), value: t('{0} 张', [tables.length]) },
    { label: t('未定位的表引用'), value: String(facts.unresolved_table_refs) },
    { label: t('结构分析'), value: facts.profile_table_count ? t('{0} 张表有分析记录', [facts.profile_table_count]) : t('未取得表级分析记录') },
    { label: t('最近受控采样'), value: facts.observation_count && facts.latest_sampled_rows != null ? t('{0} 行', [facts.latest_sampled_rows]) : facts.observation_count ? t('行数未记录') : t('无当前有效采样记录') },
    { label: t('已记录的预览行（非核验）'), value: facts.cached_preview_rows == null ? t('未取数') : t('{0} 行', [facts.cached_preview_rows]) },
    { label: t('本体知识引用'), value: String(facts.knowledge_ref_count) },
  ]
  return { items, status: t('盘点 · 不计分'), detail: [items[0].value + t('已定位源表'), items[3].label + '：' + items[3].value].join('；'),
    facts: tables.map(row => t('数据来源 {0} · {1}；引用字段：{2}；Schema 记录行数：{3}', [row.datasource_id,
      row.table_ref || [row.schema_name,row.table_name].filter(Boolean).join('.'), row.referenced_fields?.join('、') || t('未记录'), row.source_row_count ?? t('未记录')])) }
}

export function relationshipReadiness(report, relations, total) {
  let counts = report.relationship_execution || {}
  if (report.relationship_execution == null && relations.length === total && relations.length) {
    counts = {}; for (const row of relations) {
      const intent = row.relationship_definition?.realization || row.materialization_mode
      const state = ['deferred','semantic_only'].includes(intent) ? intent : row.materialization_status || 'unknown'
      counts[state] = (counts[state] || 0) + 1
    }
  }
  const labels = { blocked:t('物化阻断'), validated:t('已验证'), pending:t('待验证'), stale:t('验证已过期'), semantic_only:t('纯语义，无需物化'), deferred:t('暂缓物化'), unknown:t('状态未取数'), not_required:t('无需物化') }
  return { counts, text: Object.entries(counts).filter(([,n])=>n>0).map(([k,n])=>t('{0} {1} 条',[labels[k] || t('其他状态'),n])).join('；') || (total ? t('执行状态未取数') : t('暂无关系')) }
}

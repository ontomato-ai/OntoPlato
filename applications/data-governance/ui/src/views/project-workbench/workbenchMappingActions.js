import { t } from '@/i18n'

/**
 * 项目级 AI 任务的执行上下文：清掉「当前选中资源」这类局部锚点，
 * 让 AI 按「整个项目」作答，而不是被左树当前选中项带偏。
 *
 * 2026-11-25：原文件里的映射规则画布动作（打开 / 校验 / 回滚 / AI 生成）
 * 已随 `WorkbenchMappingRuleCanvas` 一起删除，这里只保留这一个与画布无关的纯函数。
 */
export function buildProjectWideAiExecutionContext(pageContext = {}, executionContext = {}) {
  const normalizedPageContext = pageContext && typeof pageContext === 'object' ? pageContext : {}
  const pageSelection = normalizedPageContext.selection && typeof normalizedPageContext.selection === 'object'
    ? normalizedPageContext.selection
    : {}
  const requestedSelection = executionContext.selection && typeof executionContext.selection === 'object'
    ? executionContext.selection
    : {}
  const selection = {
    ...pageSelection,
    ...requestedSelection,
    selected_tree_key: '',
    selected_node_type: '',
    selected_node_title: '',
    selectedTreeKey: '',
    selectedNodeType: '',
    selectedNodeTitle: '',
  }
  const summary = String(
    executionContext.summary
    || t('当前从本体工作台发起项目级 AI 任务，不限定当前选中资源。'),
  ).trim()
  return {
    ...executionContext,
    entity_type: null,
    entity_id: null,
    selection,
    filters: {},
    summary,
    page_context: {
      ...normalizedPageContext,
      entityType: null,
      entityId: null,
      entity_type: null,
      entity_id: null,
      selection,
      filters: {},
      summary,
    },
  }
}

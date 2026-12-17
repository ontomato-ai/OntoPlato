import { onUnmounted, watch, computed, unref } from 'vue'
import { useRoute } from 'vue-router'
import { useAiRuntimeStore } from '@/stores/ai-runtime'
import { t } from '@/i18n'


/**
 * 页面上下文接口定义
 * 用于向全局 AI 工作台提供当前页面的业务上下文
 */
export interface PageContext {
  /** 模块标识 */
  module: string
  /** 路由名称 */
  route_name?: string | null
  /** 路由路径 */
  route_path?: string | null
  /** 项目 ID */
  project_id?: number | null
  /** 实体类型 */
  entity_type?: string | null
  /** 实体 ID */
  entity_id?: string | null
  /** 当前选中内容 */
  selection?: Record<string, any>
  /** 运行时摘要 */
  runtime_summary?: Record<string, any>
  /** 筛选条件 */
  filters?: Record<string, any>
  /** 上下文摘要文本 */
  summary?: string | null
}

/**
 * 页面上下文配置（支持 getter 函数以实现响应式）
 */
export interface PageContextConfig {
  /** 模块标识 */
  module: string | (() => string) | { value: string }
  /** 获取项目 ID */
  getProjectId?: () => number | null
  /** 获取实体类型 */
  getEntityType?: () => string | null
  /** 获取实体 ID */
  getEntityId?: () => string | null
  /** 获取选中内容 */
  getSelection?: () => Record<string, any>
  /** 获取运行时摘要 */
  getRuntimeSummary?: () => Record<string, any>
  /** 获取筛选条件 */
  getFilters?: () => Record<string, any>
  /** 获取上下文摘要 */
  getSummary?: () => string | null
}

/**
 * 页面上下文注入 composable（支持两种使用方式）
 * 
 * 方式 1：手动调用（适合动态更新）
 * ```typescript
 * const { providePageContext, clearPageContext } = usePageContext()
 * 
 * providePageContext({
 *   module: 'ontology_modeling',
 *   project_id: currentProjectId.value,
 *   entity_type: 'ontology_session',
 *   entity_id: currentSessionId.value
 * })
 * ```
 * 
 * 方式 2：自动响应式（推荐）
 * ```typescript
 * usePageContext({
 *   module: 'ontology_modeling',
 *   getProjectId: () => currentProjectId.value,
 *   getEntityType: () => 'ontology_session',
 *   getEntityId: () => currentSessionId.value,
 *   getSelection: () => ({ selected_nodes: selectedNodes.value }),
 *   getRuntimeSummary: () => ({ quality_score: qualityScore.value }),
 *   getSummary: () => `当前位于本体建模页面，已加载 ${nodeCount.value} 个节点`
 * })
 * ```
 * 
 * 注意：
 * - 组件卸载时会自动清除页面上下文
 * - 页面上下文会自动添加到全局 AI 工作台的对话上下文中
 * - 使用 getter 函数时，上下文会自动响应式更新
 */
export function usePageContext(config?: PageContextConfig) {
  const route = useRoute()
  const aiRuntimeStore = useAiRuntimeStore()

  /**
   * 手动提供页面上下文
   * @param context 页面上下文对象
   */
  function providePageContext(context: PageContext) {
    if (!context?.module) {
      console.warn(t('[usePageContext] 页面上下文缺少必需的 module 字段'))
      return
    }

    aiRuntimeStore.setPageContext({
      module: context.module,
      routeName: context.route_name || route.name as string || null,
      routePath: context.route_path || route.fullPath || null,
      projectId: context.project_id ?? null,
      entityType: context.entity_type || null,
      entityId: context.entity_id || null,
      selection: context.selection || {},
      runtimeSummary: context.runtime_summary || {},
      filters: context.filters || {},
      summary: context.summary || null,
    })
  }

  /**
   * 清除页面上下文
   */
  function clearPageContext() {
    aiRuntimeStore.clearPageContext()
  }

  /**
   * 如果提供了配置，则自动设置响应式上下文
   */
  if (config) {
    const resolveModule = () => {
      const raw = config.module
      if (typeof raw === 'function') return raw()
      return unref(raw as any)
    }
    const pageContext = computed(() => ({
      module: resolveModule(),
      routeName: route.name as string || null,
      routePath: route.fullPath || null,
      projectId: config.getProjectId?.() ?? null,
      entityType: config.getEntityType?.() || null,
      entityId: config.getEntityId?.() || null,
      selection: config.getSelection?.() || {},
      runtimeSummary: config.getRuntimeSummary?.() || {},
      filters: config.getFilters?.() || {},
      summary: config.getSummary?.() || null,
    }))

    // 监听上下文变化并自动更新
    watch(
      pageContext,
      (newContext) => {
        aiRuntimeStore.setPageContext(newContext)
      },
      { immediate: true, deep: true }
    )
  }

  /**
   * 组件卸载时自动清除页面上下文
   */
  onUnmounted(() => {
    clearPageContext()
  })

  return {
    providePageContext,
    clearPageContext,
  }
}

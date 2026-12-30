import { t } from '@/i18n'
export const API_DATASOURCE_TYPE = 'http_api'

// Provider keys are not datasource types.  This map only normalizes records
// persisted before the generic API connector became the stable boundary.
export function normalizeDatasourceType(type) {
  return String(type || '').trim().toLowerCase()
}

export function isApiDatasourceType(type) {
  return normalizeDatasourceType(type) === API_DATASOURCE_TYPE
}

export function resolveApiProviderKey(type, config = {}) {
  const explicit = String(config?.provider_key || '').trim().toLowerCase()
  if (explicit) return explicit
  return ''
}

// 数据来源类型**没有前端硬编码名单**：唯一事实源是后端连接器能力矩阵
// （GET /api/v1/data-access/connectors）。曾有一份硬编码名单，它和矩阵不是同一份
// 事实源 —— 矩阵拿不到时会顶上来，多给出后端没有的类型（选了必然连不上），
// 又漏掉插件提供的类型（达梦、自定义连接器）。现场要裁掉某类内置数据来源，
// 用部署开关 DISABLED_DATASOURCE_TYPES。

export const RELATIONAL_DATASOURCE_TYPES = Object.freeze([
  'mysql',
  'polardb',
  'postgresql',
  'oracle',
  'sqlserver',
  'dm',
])

export function isRelationalDatasourceType(type) {
  return RELATIONAL_DATASOURCE_TYPES.includes(String(type || '').trim().toLowerCase())
}

export const resourceTabs = [
  { key: 'data', label: t('数据来源'), iconKey: 'database' },
  { key: 'knowledge', label: t('知识资产'), iconKey: 'book' },
  { key: 'objects', label: t('本体模型'), iconKey: 'object' },
  { key: 'questions', label: t('问答验证'), iconKey: 'question' },
  { key: 'analyticsSemantics', label: t('问数语义'), iconKey: 'semantic' },
]

export const analyticsSemanticTypeOptions = Object.freeze([
  Object.freeze({ value: 'term', label: t('业务术语') }),
  Object.freeze({ value: 'rule', label: t('业务规则') }),
  Object.freeze({ value: 'metric', label: t('指标卡片') }),
])

/**
 * 「新增连接型数据来源」动作（单一定义，多处复用）。
 * 用户 2026-09-25：创建类动作从资源树顶部上提到右栏标签栏的 + 下拉，空态里也用它，
 * 因此不能各处再抄一份（eventName/eventValue 是 ProjectWorkbench.handleWorkbenchPrimaryAction 的契约）。
 */
export const CREATE_DATASOURCE_ACTION = Object.freeze({
  key: 'create-datasource',
  label: t('新增连接型数据来源'),
  tooltip: t('新增连接型数据来源'),
  ariaLabel: t('新增连接型数据来源'),
  iconKey: 'plus',
  eventName: 'tree-action',
  eventValue: 'create',
})

const workbenchPrimaryActionsByTab = {
  data: [
    {
      key: 'upload-file-datasource',
      label: t('上传文件'),
      tooltip: t('上传文件型数据来源/文档'),
      ariaLabel: t('上传文件型数据来源/文档'),
      iconKey: 'upload',
      eventName: 'upload-file-datasource',
      className: 'pane-input-primary-action',
      primary: true,
    },
    {
      key: 'configure-project-change-policy',
      label: t('变更策略'),
      tooltip: t('配置当前项目的数据来源结构与数据变更监测策略'),
      ariaLabel: t('配置项目变更策略'),
      iconKey: 'tool',
      eventName: 'configure-project-change-policy',
      className: 'pane-input-secondary-action',
      iconOnly: true,
    },
  ],
  knowledge: [
    {
      key: 'upload-knowledge-document',
      label: t('上传'),
      tooltip: t('上传文件提取知识，或选择已有数据来源/文档发起知识提取'),
      ariaLabel: t('上传文件提取知识'),
      iconKey: 'upload',
      eventName: 'knowledge-action',
      eventValue: 'upload-document',
      className: 'pane-input-primary-action pane-knowledge-upload-action',
      primary: true,
    },
  ],
  objects: [
    {
      key: 'ai-identify-ontology',
      label: t('识别本体'),
      tooltip: t('让 AI 识别当前项目中的候选本体对象和属性'),
      ariaLabel: t('识别本体'),
      iconKey: 'thunderbolt',
      eventName: 'tree-action',
      eventValue: 'ai-identify-ontology',
      className: 'pane-ai-draft-action',
      primary: true,
    },
    {
      key: 'ai-build-ontology',
      label: t('AI 建模'),
      tooltip: t('让 AI 基于当前输入生成或更新本体模型'),
      ariaLabel: t('AI 建模'),
      iconKey: 'thunderbolt',
      eventName: 'tree-action',
      eventValue: 'ai-build-ontology',
      className: 'pane-ai-draft-action',
    },
  ],
  relations: [
    {
      key: 'ai-build-ontology',
      label: t('AI 建模'),
      tooltip: t('让 AI 基于当前输入生成或更新本体模型'),
      ariaLabel: t('AI 建模'),
      iconKey: 'thunderbolt',
      eventName: 'tree-action',
      eventValue: 'ai-build-ontology',
      className: 'pane-ai-draft-action',
      primary: true,
    },
  ],
  questions: [
    {
      key: 'extract-business-questions',
      label: t('提取问题'),
      tooltip: t('让 AI 从知识资产、数据来源和当前本体中补充业务问题'),
      ariaLabel: t('一键提取业务问题'),
      iconKey: 'thunderbolt',
      eventName: 'question-action',
      eventValue: 'extract',
      className: 'question-extract-action',
      primary: true,
    },
    {
      key: 'validate-all-business-questions',
      label: t('一键验证'),
      tooltip: t('让 AI 验证当前项目中所有已确认的业务问题'),
      ariaLabel: t('一键验证所有问题'),
      iconKey: 'thunderbolt',
      eventName: 'question-action',
      eventValue: 'validate-all',
      className: 'question-validate-all-action',
    },
  ],
  analyticsSemantics: [
    {
      key: 'extract-analytics-semantics',
      label: t('一键提取'),
      tooltip: t('让 AI 从业务问题、知识资产和源结构中提取问数术语与规则'),
      ariaLabel: t('一键提取问数语义'),
      iconKey: 'thunderbolt',
      eventName: 'analytics-semantic-action',
      eventValue: 'extract',
      className: 'extract-analytics-semantic',
      primary: true,
    },
  ],
}

export const WORKBENCH_PRIMARY_ACTIONS_BY_TAB = Object.freeze(
  Object.fromEntries(
    Object.entries(workbenchPrimaryActionsByTab).map(([key, actions]) => [
      key,
      Object.freeze(actions.map(action => Object.freeze({ ...action }))),
    ]),
  ),
)

export function getWorkbenchPrimaryActions(tabKey = '') {
  return WORKBENCH_PRIMARY_ACTIONS_BY_TAB[String(tabKey || '')] || []
}

export function resolveWorkbenchActionTabForGraphView(graphView = '') {
  return {
    source: 'data',
    knowledge: 'knowledge',
    structure: 'objects',
    relation: 'relations',
    rule: 'rules',
    questions: 'questions',
    'analytics-semantics': 'analyticsSemantics',
  }[String(graphView || '')] || ''
}

export const resourceNavigationGroups = [
  {
    key: 'materials',
    step: '1',
    label: t('建模素材'),
    items: [
      { key: 'knowledge', label: t('知识资产'), iconKey: 'book', tabKeys: ['knowledge'], defaultTab: 'knowledge' },
      { key: 'data', label: t('数据来源'), iconKey: 'database', tabKeys: ['data'], defaultTab: 'data' },
    ],
  },
  {
    key: 'model',
    step: '2',
    label: t('建模结果'),
    items: [
      { key: 'ontologyModel', label: t('本体模型'), iconKey: 'object', tabKeys: ['objects'], defaultTab: 'objects', badgeTab: 'objects' },
    ],
  },
  {
    key: 'validation',
    step: '3',
    label: t('验证模型'),
    items: [
      { key: 'questions', label: t('问答验证'), iconKey: 'question', tabKeys: ['questions'], defaultTab: 'questions' },
    ],
  },
  {
    key: 'analytics',
    step: '4',
    label: t('问数准备'),
    items: [
      { key: 'analyticsSemantics', label: t('问数语义'), iconKey: 'semantic', tabKeys: ['analyticsSemantics'], defaultTab: 'analyticsSemantics' },
    ],
  },
  {
    key: 'sync',
    step: '5',
    label: t('数据同步'),
    items: [
      { key: 'sync', label: t('数据同步'), iconKey: 'sync', tabKeys: [], defaultTab: 'sync', targetModule: 'data-sync-plugin' },
    ],
  },
]

export const resourceNavigationItems = resourceNavigationGroups.flatMap(group => group.items)

export function resolveResourceNavigationItem(tabKey = '') {
  return resourceNavigationItems.find(item => item.tabKeys.includes(tabKey)) || null
}

export const defaultLeftPanelState = Object.freeze({
  navigationCompact: false,
  resourcePaneVisible: true,
})

function normalizeLeftPanelState(state = {}) {
  return {
    navigationCompact: typeof state.navigationCompact === 'boolean'
      ? state.navigationCompact
      : defaultLeftPanelState.navigationCompact,
    resourcePaneVisible: typeof state.resourcePaneVisible === 'boolean'
      ? state.resourcePaneVisible
      : defaultLeftPanelState.resourcePaneVisible,
  }
}

export function transitionLeftPanelState(state, action) {
  const currentState = normalizeLeftPanelState(state)
  if (action === 'toggle-resource-pane') {
    return {
      ...currentState,
      resourcePaneVisible: !currentState.resourcePaneVisible,
    }
  }
  if (action === 'toggle-navigation-compact') {
    return {
      ...currentState,
      navigationCompact: !currentState.navigationCompact,
    }
  }
  if (action === 'reveal-resource-pane') {
    return {
      ...currentState,
      resourcePaneVisible: true,
    }
  }
  // 「把图谱放到最大」用（用户 2026-10-10 十三次反馈）：只收起/展开左树，
  // 与"收起资源列表"共用同一个可见性开关，所以不新增布局分支、不进 CSS 网格。
  if (action === 'hide-resource-pane') {
    return {
      ...currentState,
      resourcePaneVisible: false,
    }
  }
  return currentState
}

export function resolveLeftPanelTrackWidth(state, expandedWidth = 400) {
  const currentState = normalizeLeftPanelState(state)
  // 模块导航条（activity-bar）已删除（用户 2026-09-25 要求）：左栏宽度就是资源树宽度，
  // 不再叠加 navigationWidth(120/54)。
  if (!currentState.resourcePaneVisible) return 0
  const width = Number(expandedWidth)
  return Number.isFinite(width) && width > 0 ? width : 400
}

export const governanceModalTabs = [
  { key: 'working', label: t('草稿'), description: t('当前可编辑') },
  { key: 'candidates', label: t('待提交版本'), description: t('已暂存，可稍后发布') },
  { key: 'published', label: t('已固化版本'), description: t('已固化，不直接修改') },
  // 「建模决策留痕」暂隐藏：端到端加载较重且信息密度不足，先收敛到治理入口的主流程。
]

export const rightPanelTabs = [
  { key: 'ai', label: 'AI', iconKey: 'message' },
  { key: 'inspector', label: t('资源'), iconKey: 'file' },
]

// 数据来源/表/字段的「变更」TAB 已移除：变更统一到画布底部的「变更待办」入口集中处理
export const inspectorTabs = [
  { key: 'detail', label: t('概览') },
  { key: 'issues', label: t('问题') },
  { key: 'history', label: t('历史') },
]

// 本体对象详情暂不展示「业务能力」标签，保留 Action / Function 实现供后续恢复。
// 「问题」TAB 已移除：本体对象/属性的问题统一走画布底部「本体问题清单」，
// 此处没有独立的问题区块内容（原 TAB 只是重复概览）。
// 「变更」TAB 已移除：变更统一走项目级「变更待办中心」（含逐条处理与 AI 融合），
// 对象上的变更数量仍通过树/图谱的变更徽标提示，点击徽标直达变更待办中心。
export const ontologyObjectInspectorTabs = [
  { key: 'detail', label: t('概览') },
]

export const knowledgeInspectorTabs = [
  { key: 'detail', label: t('详情') },
]

export const knowledgeGroupInspectorTabs = [
  { key: 'detail', label: t('概览') },
  { key: 'list', label: t('清单') },
  { key: 'references', label: t('引用') },
]

export const defaultDrawerTableColumns = [
  { key: 'name', label: t('字段') },
  { key: 'alias', label: t('含义') },
  { key: 'type', label: t('类型') },
  { key: 'ontology', label: t('本体映射') },
  { key: 'role', label: t('角色') },
  { key: 'status', label: t('状态') },
]

export const objectAttributeColumns = [
  { key: 'alias', label: t('属性') },
  { key: 'name', label: t('英文名') },
  { key: 'type', label: t('类型') },
  { key: 'role', label: t('角色') },
  { key: 'status', label: t('状态') },
]




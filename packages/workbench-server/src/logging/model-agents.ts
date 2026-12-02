/**
 * Agent identity inside LLM logs and diagnosis display names.
 *
 * Independent of request language or APP_DEFAULT_LOCALE. Diagnosis interprets the agentName
 * in historical service logs and data engine backend logs into display names via this catalog,
 * falling back to the raw name when absent.
 */
export type ModelAgentRole =
  | "taskPlanner"
  | "analysis"
  | "reply"
  | "dataResolver"
  | "abcDescription"
  | "conclusion"
  | "fieldAdapter"
  | "hotDataStatic"
  | "hotDataDynamic"
  | "abcHarnessAnswer"
  | "answerEvaluator"
  | "followUp"
  | "chartPlanner"
  | "analysisDimension"
  | "analysisReport"
  | "hotReportMatcher"
  | "analysisLoop"
  | "analysisLoopSubAgent";

export interface ModelAgentCatalog {
  /** The agentName a role writes into logs; roles listed in the catalog also carry a display name. */
  roles: Record<ModelAgentRole, { agentName: string; displayName?: string }>;
  /** Names in this service's logs outside the roles above: fixed names and historical names. */
  otherDisplayNames: Record<string, string>;
  /** agentName of the data engine backend's agent-llm logs. */
  backendDisplayNames: Record<string, string>;
}

const MODEL_AGENT_CATALOG: ModelAgentCatalog = {
  roles: {
    taskPlanner: { agentName: "标准问数-TaskPlanner", displayName: "1.1任务规划员" },
    analysis: { agentName: "标准问数-Analysis", displayName: "1.4知识验证员" },
    reply: { agentName: "标准问数-Reply" },
    dataResolver: { agentName: "标准问数-DataResolver", displayName: "3.20数据解析员" },
    abcDescription: { agentName: "数据查询-AbcDescription", displayName: "1.6ABC描述生成员" },
    conclusion: { agentName: "数据查询-Conclusion", displayName: "3.2结论生成员" },
    fieldAdapter: { agentName: "数据查询-FieldAdapter", displayName: "3.3字段展示规划员" },
    hotDataStatic: { agentName: "数据查询-HotDataStatic", displayName: "3.5热数据静态查询员" },
    hotDataDynamic: { agentName: "数据查询-HotDataDynamic", displayName: "3.6热数据动态查询员" },
    abcHarnessAnswer: { agentName: "数据查询-AbcHarnessAnswer", displayName: "3.19深度思考答案润色员" },
    answerEvaluator: { agentName: "评测-答案", displayName: "3.8自动评测员" },
    followUp: { agentName: "追问助手", displayName: "3.15追问助手" },
    chartPlanner: { agentName: "图表-ChartPlanner", displayName: "3.17图表规划员" },
    analysisDimension: { agentName: "深度分析-Dimension", displayName: "3.16深度分析维度规划员" },
    analysisReport: { agentName: "深度分析-Report", displayName: "3.18深度分析报告生成员" },
    hotReportMatcher: { agentName: "深度分析-HotReportMatcher", displayName: "3.22热报告匹配员" },
    analysisLoop: { agentName: "深度分析-Loop" },
    analysisLoopSubAgent: { agentName: "深度分析-LoopSubAgent" },
  },
  otherDisplayNames: {
    TaskPlanner: "1.1任务规划员",
    "标准问数-Router": "1.1问数路由员",
    "标准问数-Planner": "1.2问数编排员",
    "标准问数-Clarification": "1.3意图澄清员",
    "标准问数-Visualization": "1.5可视化规划员",
    "API-TitleGenerator": "3.1标题生成员",
    "数据查询-HotDataReport": "3.7热数据报告员",
    "Skill-Matcher": "3.9技能匹配员",
    "Dashboard-ChartFieldPlanner": "3.11看板字段规划员",
    "Dashboard-AppendPlanner": "3.12看板追加规划员",
    "Dashboard-DashboardPlanner": "3.13看板规划员",
    "Dashboard-ChartAnalyzer": "3.14看板图表分析员",
    "深度分析-ChartGenerator": "3.17深度分析图表生成员",
  },
  backendDisplayNames: {
    splitQuestion: "2.1问题分析员",
    QUESTION_SPLITER: "2.1问题分析员",
    QUESTION_SPLITER_V0: "2.1问题分析员",
    QUESTION_SPLITER_V1: "2.1问题分析员",
    ABC_PROGRAMMER: "2.1 ABCHarness程序员",
    DSLCooker: "2.2DSL生成员",
    DSL_COOKER: "2.2DSL生成员",
    afterCalculator: "2.3数据分析专家",
    TOOL_AND_PYTHON_CALCULATOR: "2.3数据分析专家",
    questionCardInstancer: "5.2指标模版操作员（判定生成）",
    QUESTION_CARD_INSTANCER: "5.2指标模版操作员（判定生成）",
    questionCardGenerator: "5.3通用指标模板生成员",
    QUESTION_CARD_GENERATOR: "5.3通用指标模板生成员",
    READ_FUNCTION_MAKER: "5.4读取 Function 生成员",
    STATIC_READ_FUNCTION_NAME_MAKER: "5.5已实例化 Function 命名员",
    READ_FUNCTION_INSTANCER: "5.6读取 Function 实例化员",
    dslDescriber: "6.1DSL逻辑解释员",
    DSL_DESCRIBER: "6.1DSL逻辑解释员",
    afterCalculateDescriber: "6.2后算逻辑解释员",
    AFTER_CALCULATE_DESCRIBER: "6.2后算逻辑解释员",
    questionChecker: "6.3查询逻辑解释员",
    QUESTION_CHECKER: "6.3查询逻辑解释员",
  },
};

export function modelAgentCatalog(): ModelAgentCatalog {
  return MODEL_AGENT_CATALOG;
}

export function modelAgentName(role: ModelAgentRole): string {
  return MODEL_AGENT_CATALOG.roles[role].agentName;
}

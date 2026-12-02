import type { WorkbenchProduct } from "@ontomato/workbench-server/product/types";

export const enterpriseProduct = {
  migrationLockKey: "data-agent:postgres-business-migrations",
  subgraphFence: "data-agent-subgraph",
  analysisMcpServerName: "data-agent-analysis-agents",
  opsMcpServerName: "data-agent-ops-agent",
  logDirEnvName: "DATA_AGENT_LOG_DIR",
  logSource: "data-agent",
  appLogSourceType: "data-agent-app",
  logIdPatterns: {
    sessionId: /session[\s_-]*id\s*[=：:-]\s*([a-zA-Z0-9_-]+)/i,
    backendNodeId: /backend[\s_-]*node[\s_-]*id\s*[=：:-]\s*([a-zA-Z0-9_.:-]+)/i,
  },
  datasetClassPathPatterns: {
    line: /^(\/[^\s,，]+)/,
    tableCell: /^(\/[^\s,，|]+)/,
  },
  diagnosisWorkspaceNames: {
    rawLogs: "原始日志",
    prompts: "提示词",
    diagnostics: "诊断结果",
    subTurns: "子Turn",
    upstreamTurns: "上游Turn",
    queryLogicFile: "mqls_logic.md",
  },
  serviceHealthNames: {
    backendGroup: "后端 datarag",
    backendDefault: "datarag",
  },
  groupColumnHeader: "分组",
  primaryDimensionHeaders: {
    exact: ["区县名称", "区县", "名称"],
    contains: ["地区", "区域", "区县", "城市", "市", "省"],
  },
  userDataKeywords: { data: ["数据", "data", "值"], option: ["option", "选项"] },
  migrationCopy: {
    recordsMustBeObjects: (field) => `${field} 必须是对象数组`,
    summaryTitle: "综合总结",
    dimensionValueSeparator: "：",
    conversionFailed: (message) => `历史过程记录无法转换：${message}`,
  },
} as const satisfies WorkbenchProduct;

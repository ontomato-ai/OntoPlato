import type { WorkspaceArtifactText } from "@ontomato/workbench-server/platform/diagnosis/observe/workspace-artifact/artifact-text";

/** 企业迁出前的诊断产物文本协议（c0287200 的 prompt-unified-writer 与 post-processor）。 */
export const enterpriseWorkspaceArtifactText: WorkspaceArtifactText = {
  promptMarkers: {
    systemPrompt: "系统提示词",
    userPrompt: "用户提示词",
    reasoning: "模型思考",
    llmOutput: "大模型输出",
    toolCall: "工具调用",
    toolReturn: "工具返回",
    message: "消息",
  },
  roundTitlePattern: /^##\s+调用\s+\d+(?:（原始序号=[^）]+）)?\s*$/,
  subQueryFilenameWord: "子查询",
  roundTitle(round, originalRound) {
    if (originalRound === undefined) return `## 调用 ${round}`;
    return `## 调用 ${round}（原始序号=${originalRound}）`;
  },
  backendEvidence: {
    agentLlmEmpty: "agent-llm 记录为空：未找到该 sessionId 的后端 LLM 调用记录",
    agentLlmFailed: "agent-llm 记录获取失败：",
    diagnosticEventsEmpty: "diagnostic-events 记录为空：未找到该 sessionId 的后端诊断事件",
    diagnosticEventsFailed: "diagnostic-events 获取失败：",
    noSession: "未定位节点：查询记录里没有后端会话",
    noLogWindow: "未找到后端运行日志时间窗，已跳过 backend.log 切片",
    logSliceFailed: "后端运行日志切片获取失败：",
    logEmpty: "backend.log 为空：未找到该时间窗内的后端运行日志",
    separator: "；",
    failureMessagePattern: /失败|异常|failed|error/i,
  },
  foldedTableHint: { pattern: /，?点击展开查看全部/g, replacement: "未写入快照" },
};

/**
 * Text protocol inside diagnosis workspace artifacts: segment markers of prompt artifacts and sub-query file names,
 * backend evidence notes and their failure decisions, and the rewrite of collapsed-table summaries in response snapshots.
 * Independent of request language; code reads by semantic key and never branches on display words.
 */
import type { PromptTranscriptFormat } from "@ontomato/contracts/observe";

/** Prompt marker words and turn-title recognition rules belong to the shared contract PromptTranscriptFormat. */
export interface WorkspaceArtifactText extends PromptTranscriptFormat {
  /** Prompt file-name fragment of a sub-query try session: `-<word><sub-query number>-try-<n>`. */
  subQueryFilenameWord: string;
  /**
   * Turn title of a prompt artifact. The second parameter is passed only when originalRound differs from round;
   * when omitted it is an ordinary turn (number taken as originalRound ?? round).
   */
  roundTitle(round: number, originalRound?: number): string;
  /**
   * Note text of backend evidence collection (agent-llm, diagnostic-events, backend.log). `…Failed` is followed by external error details;
   * multiple notes and multi-node failures are joined by `separator`. post_process_status uses `failureMessagePattern` to decide whether a
   * note means a fetch failure; the copy and the rule come as a pair.
   */
  backendEvidence: {
    agentLlmEmpty: string;
    agentLlmFailed: string;
    diagnosticEventsEmpty: string;
    diagnosticEventsFailed: string;
    noSession: string;
    noLogWindow: string;
    logSliceFailed: string;
    logEmpty: string;
    separator: string;
    failureMessagePattern: RegExp;
  };
  /** The expand hint inside a collapsed-table summary, rewritten as a note that it was not written into the snapshot. */
  foldedTableHint: { pattern: RegExp; replacement: string };
}

const WORKSPACE_ARTIFACT_TEXT: WorkspaceArtifactText = {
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

export function workspaceArtifactText(): WorkspaceArtifactText {
  return WORKSPACE_ARTIFACT_TEXT;
}

/**
 * AI 执行状态类型定义
 */

/** AI 决策行动类型 */
export type AIDecisionAction =
  | 'explore'      // 探索：收集更多信息
  | 'execute'      // 执行：调用技能/工具
  | 'evaluate'     // 评估：验证质量
  | 'refine'       // 改进：修正结果
  | 'ask_user'     // 询问用户：需要用户决策
  | 'wait'         // 等待：暂停执行

/** AI 决策结果 */
export interface AIDecision {
  action: AIDecisionAction
  skill_key?: string
  tool_key?: string
  params: Record<string, any>
  requires_user_confirmation: boolean
  confirmation_reason?: string
  is_complete: boolean
  reasoning: string  // AI 决策理由
}

/** 质量 Gate 类型 */
export type QualityGateType =
  | 'sql_syntax'              // SQL 语法校验
  | 'ontology_12_principles'  // 本体 12 条原则
  | 'import_success_rate'     // 导入成功率
  | 'human_confirmation'      // 人工确认

/** 质量 Gate 状态 */
export type QualityGateStatus =
  | 'pending'    // 等待
  | 'checking'   // 校验中
  | 'passed'     // 通过
  | 'failed'     // 失败

/** 质量 Gate 结果 */
export interface QualityGateResult {
  gate_type: QualityGateType
  status: QualityGateStatus
  quality_score?: number
  issues?: string[]
  suggestions?: string[]
}

/** 人工确认状态 */
export interface UserConfirmationState {
  required: boolean
  reason: string
  decision_data?: Record<string, any>
  confirmed?: boolean  // 用户是否已确认
}

/** 执行进度 */
export interface ExecutionProgress {
  current_phase: string
  total_phases: number
  harness_iteration?: number
  harness_max_iterations?: number
  quality_score?: number
}

/** AI 执行状态（完整） */
export interface AIExecutionState {
  // AI 决策状态
  aiDecision: AIDecision | null
  
  // 质量 Gate 状态
  qualityGate: QualityGateResult | null
  
  // 人工确认状态
  userConfirmation: UserConfirmationState | null
  
  // 执行进度
  executionProgress: ExecutionProgress
  
  // WebSocket 连接状态
  websocketConnected: boolean
  websocketChannel?: string
}

/** WebSocket 消息类型 */
export interface WebSocketMessage {
  type:
    | 'ai_decision'
    | 'harness_iteration'
    | 'user_confirmation_required'
    | 'execution_completed'
    | 'execution_failed'
    | 'runtime_started'
  data: Record<string, any>
  timestamp?: string
}

/** 默认 AI 执行状态 */
export function createDefaultAIExecutionState(): AIExecutionState {
  return {
    aiDecision: null,
    qualityGate: null,
    userConfirmation: null,
    executionProgress: {
      current_phase: 'idle',
      total_phases: 0,
    },
    websocketConnected: false,
  }
}


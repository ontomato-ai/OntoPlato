export type ConversationRole = 'user' | 'assistant' | 'system' | 'tool'

export interface ConversationSession {
  conversation_id: string
  project_id?: number | null
  module?: string | null
  stage?: string | null
  title?: string | null
  related_entity_type?: string | null
  related_entity_id?: string | null
  status?: string | null
  runtime_status?: string | null
  last_execution_status?: string | null
  current_summary?: string | null
  read_state?: string | null
  unread_count?: number
  has_unread?: boolean
  is_pinned?: boolean
  is_favorite?: boolean
  last_message_at?: string | null
  last_accessed_at?: string | null
  created_at?: string | null
  updated_at?: string | null
}

export interface ConversationMessage {
  message_id: string
  role: ConversationRole
  message_type?: string
  content?: string
  structured_payload?: Record<string, any> | null
  created_at?: string
}

export interface PageContextPayload {
  module: string
  routeName?: string | null
  routePath?: string | null
  projectId?: number | null
  entityType?: string | null
  entityId?: string | null
  selection?: Record<string, any>
  runtimeSummary?: Record<string, any>
  filters?: Record<string, any>
  summary?: string | null
}

export interface WorkbenchUploadItem {
  id: string
  file: File
  fileName: string
  fileSize: number
  progress: number
  uploadStatus: 'queued' | 'uploading' | 'uploaded' | 'failed'
  parseStatus: 'waiting' | 'context_ready' | 'stored' | 'failed'
  destination: 'conversation_attachment' | 'knowledge_asset' | 'data_source' | 'auto'
  conversationId?: string
  attachmentId?: string
  error?: string
}

export interface WorkbenchLayoutPreference {
  x: number
  y: number
  width: number
  height: number
  sidebarWidth: number
  open: boolean
}

export interface ThreadDetail {
  conversation: ConversationSession | null
  messages: ConversationMessage[]
  attachments: any[]
  contextItems: any[]
  latestExecution?: any
}

export interface RuntimeView {
  items: WorkbenchTimelineItem[]
  nextSequence: number
  sourceMessageId?: string
  // P1-3: the display-projection version this view was derived under. A page
  // or stream stamped with a different version invalidates the cached items.
  projectionVersion?: string
  // 长会话分页（2026-09-30）：首屏只回放最近一窗；hasEarlier 表示还有更早的记录，
  // earliestSequence 是本窗最旧事件的 sequence（"加载更早"用它做 before_sequence）。
  hasEarlier?: boolean
  earliestSequence?: number
}

export interface WorkbenchTimelineItem {
  id: string
  eventId?: string
  groupId?: string
  event_type?: string
  _type?: 'message' | 'reasoning' | 'reasoning_status' | 'execution_event' | 'clarification_part' | 'ask_status' | 'completion_meta'
  role?: string
  content?: string
  delta?: string
  title?: string
  summary?: string
  status?: string
  original_status?: string
  eventType?: string
  timestamp?: number | string
  sequence?: number
  event_index?: number
  sourceMessageId?: string
  source_message_id?: string
  sourceKind?: string
  ask_request_id?: string
  interrupt_id?: string
  ask_status?: 'pending' | 'submitting' | 'resolved' | 'cancelled' | 'superseded' | 'timed_out' | string
  answer?: Record<string, any>
  answer_content?: string
  param_name?: string
  param_type?: string
  context?: string
  options?: any[]
  questions?: any[]
  interaction_kind?: string
  credential_required?: boolean
  draft_id?: string
  credential_endpoint?: string
  fields?: any[]
  blocking?: boolean
  truncated?: boolean
  parent_message_id?: string
  model_request_id?: string
  diagnostic_id?: string
  state?: string
  phase?: string
  attempt?: number
  max_attempts?: number
  retry_count?: number
  max_retries?: number
  retryable?: boolean
  reason?: { code?: string; summary?: string } | string | null
  root_trace_id?: string
  agent_run_id?: string
  display?: Record<string, any>
  files?: any[]
  memory?: Record<string, any>
  artifacts?: any[]
  action_links?: any[]
  next_actions?: any[]
  suggested_next_questions?: string[]
  completion_state?: string
  contract_summary?: string
  raw?: any
  trace?: Record<string, any>
}

export interface AgentStateProjection {
  conversation_id: string
  runtime_status?: string
  todos?: any[]
  files?: any[]
  artifacts?: any[]
  interrupt?: any
  tool_calls?: any[]
  checkpoint?: Record<string, any>
}

export interface WorkbenchTurnItem {
  id: string
  blockKind: string
  presentationKind: string
  title: string
  content?: string
  summary?: string
  status?: string
  timestamp?: string | number
  sequence?: number
  sourceKind?: string
  truncated?: boolean
  files?: any[]
  artifacts?: any[]
  action_links?: any[]
  next_actions?: any[]
  suggested_next_questions?: string[]
  trace?: Record<string, any>
  /** 排查用 ID（执行链 trace / run，来自后端 display 投影的 debug_trace_id）。 */
  debugTraceId?: string
  display?: Record<string, any>
  raw?: any
}

export interface WorkbenchTurnSection {
  id: string
  kind: 'user' | 'process' | 'reasoning' | 'output' | 'review'
  title?: string
  items: WorkbenchTurnItem[]
}

export interface WorkbenchTurn {
  id: string
  sourceMessageId?: string
  createdAt?: string
  completedAt?: string | number
  sections: WorkbenchTurnSection[]
}

export interface TriggerExecutionPayload {
  conversationId?: string | null
  module?: string | null
  action?: string | null
  actionLabel?: string | null
  instruction?: string | null
  projectId?: number | null
  projectName?: string | null
  params?: Record<string, any>
  executionContext?: Record<string, any>
  files?: any[]
  displayFiles?: any[]
  autoOpen?: boolean
}

export interface EnsureWorkbenchConversationOptions {
  projectId?: number | null
  projectName?: string
  routeName?: string | null
  routePath?: string | null
  module?: string | null
  actionLabel?: string
  entityType?: string | null
  entityId?: string | number | null
  persist?: boolean
}


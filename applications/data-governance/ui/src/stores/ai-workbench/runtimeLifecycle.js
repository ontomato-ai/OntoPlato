const RUNNING_STATUSES = new Set([
  'streaming',
  'running',
  'in_progress',
  'processing',
  'executing',
  'queued',
  'pending',
  'waiting_first_token',
  'model_streaming',
  'tool_running',
  'quality_review',
])

const WAITING_USER_INPUT_STATUSES = new Set([
  'waiting_user_input',
  'waiting_confirmation',
  'pending_confirmation',
  'suspended',
])

export function normalizeConversationRuntimeStatus(value) {
  const raw = String(value || '').trim().toLowerCase()
  if (WAITING_USER_INPUT_STATUSES.has(raw)) return 'waiting_user_input'
  if (RUNNING_STATUSES.has(raw)) return 'running'
  return 'ended'
}

export function isWaitingForUserInput(runtimeState, interrupt) {
  const rawStatus = runtimeState?.runtime_status
    || runtimeState?.last_execution_status
    || runtimeState?.execution_status
    || runtimeState?.status
  return normalizeConversationRuntimeStatus(rawStatus) === 'waiting_user_input'
    && Boolean(interrupt && (
      interrupt.interrupt_id
      || interrupt.ask_request_id
      || interrupt.source_message_id
    ))
}

export function buildUserInputResumePayload(content, interrupt = {}) {
  const structuredAnswer = content && typeof content === 'object'
    && Array.isArray(content.answers)
    ? content
    : null
  const userInput = structuredAnswer ? '' : String(content || '').trim()
  if (!structuredAnswer && !userInput) return null
  const payload = {
    interrupt_id: String(interrupt.interrupt_id || ''),
    source_message_id: String(interrupt.source_message_id || ''),
    param_name: String(interrupt.param_name || ''),
    checkpoint_thread_id: String(interrupt.checkpoint_thread_id || ''),
    checkpoint_ns: String(interrupt.checkpoint_ns || ''),
  }
  if (structuredAnswer) payload.answer = structuredAnswer
  else payload.user_input = userInput
  const askRequestId = String(interrupt.ask_request_id || interrupt.request_id || '').trim()
  if (askRequestId) payload.ask_request_id = askRequestId
  return payload
}

export function buildCredentialResumePayload(credentialRef, interrupt = {}) {
  const ref = String(credentialRef || '').trim()
  if (!ref) return null
  const payload = {
    credential_ref: ref,
    interrupt_id: String(interrupt.interrupt_id || ''),
    source_message_id: String(interrupt.source_message_id || ''),
    checkpoint_thread_id: String(interrupt.checkpoint_thread_id || ''),
    checkpoint_ns: String(interrupt.checkpoint_ns || ''),
  }
  const askRequestId = String(interrupt.ask_request_id || interrupt.request_id || '').trim()
  if (askRequestId) payload.ask_request_id = askRequestId
  return payload
}

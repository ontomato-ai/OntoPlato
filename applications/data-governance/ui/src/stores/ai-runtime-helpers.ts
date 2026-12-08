import { t } from '@/i18n'
export {
  applyRuntimeEvent,
  clampWorkbenchLayout,
  conversationGoalPhaseLabel,
  conversationIndicatorSummary,
  conversationStatusIndicator,
  getWorkbenchDefaultLayout,
  getWorkbenchLayoutStorageKey,
  hasUnreadConversation as hasUnreadWorkbenchConversation,
  normalizeConversationDetail,
  normalizeConversationList,
  normalizePageContext,
  normalizeRuntimeReplay,
  projectThreadTurns as buildWorkbenchTurnSections,
  resolveConversationRuntimeStatus,
  sortConversations as sortConversationsByUpdatedAt,
} from './ai-workbench/projection'

export function normalizeAssistantDisplayContent(raw: any): string {
  if (raw === null || raw === undefined) return ''
  if (typeof raw === 'object') {
    return extractAssistantDisplayField(raw)
  }
  const text = String(raw).trim()
  if (!text) return ''
  try {
    const parsed = JSON.parse(text)
    if (parsed && typeof parsed === 'object' && !Array.isArray(parsed)) {
      return extractAssistantDisplayField(parsed) || text
    }
  } catch {
    // plain markdown
  }
  return text
}

export function messageSourceId(message: any): string {
  const payload = message?.structured_payload || {}
  return String(payload.source_message_id || payload.sourceMessageId || '')
}

export function inferFileType(file: File): string {
  if (file.type) return file.type
  return file.name.includes('.') ? file.name.split('.').pop() || 'unknown' : 'unknown'
}

export function normalizeModuleKey(module?: string | null) {
  return module || null
}

export function resolveStageByModule(module?: string | null) {
  if (module === 'ontology_modeling') return 'phase_c_ontology_modeling'
  if (module === 'knowledge_extraction') return 'phase_d_knowledge_extraction'
  if (module === 'mapping_rule_design') return 'phase_e_mapping_rule_design'
  return null
}

export function resolveContextStage(context: any) {
  return resolveStageByModule(context?.module || null)
}

export function buildPageContextSignature(context: any) {
  if (!context) return ''
  return JSON.stringify(context)
}

export function buildWorkbenchTitle(options: any) {
  return options?.projectName ? t('{0}-AI工作台', [options.projectName]) : t('AI工作台')
}

function extractAssistantDisplayField(payload: Record<string, any>): string {
  for (const key of ['回复内容', 'response_content', 'response', 'reply', 'message', 'assistant_message', 'ai_response', 'content', 'final_content']) {
    const value = payload?.[key]
    if (typeof value === 'string' && value.trim()) return value.trim()
  }
  return ''
}

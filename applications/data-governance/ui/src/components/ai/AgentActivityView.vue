<template>
  <ChatView
    class="agent-transcript-view"
    :turns="agentConversationTurns"
    :sending="agentRunning"
    :loading="loading"
    :enable-empty-advice="false"
    :empty-title="agent?.display_name || agent?.label || 'Agent'"
    :empty-hint="$t('该 Agent 尚未返回消息')"
    surface="side-panel"
    read-only
  />
</template>

<script setup>
import { computed } from 'vue'
import ChatView from './ChatView.vue'
import { projectAgentTranscriptTurns } from '@/utils/agentTranscript'

const props = defineProps({
  agent: { type: Object, default: () => ({}) },
  executionChain: { type: Object, default: null },
  loading: { type: Boolean, default: false },
})

const agentTranscript = computed(() => {
  const runId = String(props.agent?.agent_run_id || '')
  return props.executionChain?.agent_transcripts?.[runId] || null
})

const agentConversationTurns = computed(() => (
  projectAgentTranscriptTurns(agentTranscript.value, props.agent)
))

const agentRunning = computed(() => {
  const status = String(props.agent?.status || '').toLowerCase()
  return ['running', 'queued', 'pending', 'waiting_first_token', 'model_streaming', 'tool_running'].includes(status)
})
</script>

<style scoped>
.agent-transcript-view {
  min-height: 0;
  height: 100%;
  flex: 1;
}
</style>

<script setup>
import ProjectConversationRail from '@/components/app-shell/ProjectConversationRail.vue'
import { useMember } from '@ontomato/sdk/panel'
import { onBeforeUnmount } from 'vue'
const props = defineProps({ context: { type: Object, required: true } })
const {
  showFullRail,
  conversationList,
  archivedList,
  id,
  listLoading,
  moveConversation,
  changeSession,
  attachHistory,
  sessions,
  sessionRow,
  notice
} = props.context

const history = useMember()
let sequence = 0
async function refresh() {
  const stamp = ++sequence
  listLoading.value = true
  try {
    const result = await history.data.read('sessions', {})
    if (stamp !== sequence) return
    sessions.value = result.status === 'ready' ? result.value.rows.flatMap(sessionRow) : []
    if (!['ready', 'empty'].includes(result.status)) notice.value = '无法读取格物历史会话'
  } catch (error) {
    if (stamp !== sequence) return
    sessions.value = []
    notice.value = error.message
  } finally {
    if (stamp === sequence) listLoading.value = false
  }
}
const detach = attachHistory(refresh)
onBeforeUnmount(() => {
  sequence++
  listLoading.value = false
  detach()
})
void refresh()
</script>

<template>
  <ProjectConversationRail
    :collapsed="!showFullRail"
    :conversations="conversationList"
    :archived-conversations="archivedList"
    :active-id="id"
    :loading="listLoading"
    @archive="moveConversation($event,true)"
    @restore="moveConversation($event,false)"
    @create="changeSession(null)"
    @select="changeSession" />
</template>

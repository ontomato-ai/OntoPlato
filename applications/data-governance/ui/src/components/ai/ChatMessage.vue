<template>
  <div v-if="!isEmptyReply" class="chat-msg" :class="[message.role, { streaming: isStreaming }]" :data-chat-message-id="message.id">
    <div class="msg-body" :class="{ 'msg-self': message.role === 'user' }">
      <!-- 用户 2026-09-30：**去掉「我」/「AI」角色前缀**（对齐 deepseek-harness 的极简：
           谁说的话由气泡位置与底色区分，不额外挂一个角色标签）。 -->
      <div class="msg-bubble" :class="{ 'bubble-user': message.role === 'user' }">
        <div class="msg-text markdown-body" v-html="rendered" />
        <!-- 超长正文兜底（2026-09-30）：默认只渲染前一段，剩下的按需展开，避免一轮超长输出拖垮渲染 -->
        <button
          v-if="isLongContent"
          type="button"
          class="msg-expand-long"
          @click="expandedLongContent = !expandedLongContent"
        >
          {{ expandedLongContent ? $t('收起全文') : $t('展开全文（还有约 \u007b0\u007d 字未渲染）', [hiddenCharCount]) }}
        </button>
        <div v-if="message.contextItems?.length" class="message-context-strip">
          <div
            v-for="context in message.contextItems"
            :key="context.kind || context.title"
            class="message-context-group"
          >
            <div class="message-context-head">
              <DatabaseOutlined
                class="message-context-icon"
                aria-hidden="true"
              />
              <span class="message-context-title">{{ context.title || $t('本轮上下文') }}</span>
              <small
                v-if="context.summary"
                class="message-context-summary"
              >
                {{ context.summary }}
              </small>
            </div>
            <div class="message-context-list">
              <div
                v-for="item in context.items || []"
                :key="item.id || item.name"
                class="message-context-chip"
                :title="contextItemTitle(item)"
              >
                <div class="context-source-main">
                  <span class="context-source-name">{{ item.name }}</span>
                  <span
                    v-if="item.type"
                    class="context-source-type"
                  >
                    {{ item.type }}
                  </span>
                  <span
                    v-if="item.tableCount"
                    class="context-source-summary"
                  >
                    {{ $t('\u007b0\u007d 张表', [item.tableCount]) }} </span>
                </div>
                <div
                  v-if="item.tables?.length"
                  class="context-source-table-list"
                  :aria-label="$t('数据表明细')"
                >
                  <span
                    v-for="table in item.tables"
                    :key="table"
                    class="context-source-table-tag"
                  >
                    {{ table }}
                  </span>
                </div>
              </div>
            </div>
          </div>
        </div>
        <div v-if="message.files?.length" class="message-file-strip">
          <div class="message-file-strip-head">
            <span>{{ $t('本轮附件') }}</span>
            <span class="message-file-count">{{ message.files.length }}</span>
          </div>
          <div class="message-file-list">
            <button
              v-for="file in message.files"
              :key="file.attachment_id || file.file_id || file.download_url || file.file_name"
              class="message-file-chip"
              type="button"
              :title="file.file_name || file.name"
              @click="downloadFile(file)"
            >
              <span class="file-name">{{ file.file_name || file.name }}</span>
              <span class="message-file-download-cue">{{ $t('下载') }}</span>
            </button>
          </div>
        </div>
        <span v-if="isStreaming" class="cursor" />
      </div>
      <div class="msg-time">{{ formatTime(message.timestamp) }}</div>
    </div>
  </div>
</template>

<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { DatabaseOutlined } from '@ant-design/icons-vue'
import { formatAppTime } from '@/utils/time.js'
import { renderWorkbenchMarkdown } from '@/utils/workbenchMarkdown.js'
import { clipChatContent, hiddenChatContentLength, isLongChatContent } from '@/utils/chatLongContent.js'
import { downloadProtectedFile } from '@/utils/protectedDownload'
import { t } from '@/i18n'

const props = defineProps<{
  message: { id: string; role: string; content: string; timestamp: string; files?: any[]; contextItems?: any[] }
  isStreaming?: boolean
}>()

/**
 * 超长正文的渲染兜底（2026-09-30 用户反馈：一轮对话 AI 可能输出很多东西，
 * 内网机器上整段 markdown 解析 + 排版很吃性能）。
 * 超过阈值时**只解析前一段**，剩下的等用户点「展开全文」再渲染；
 * 阈值取得比较大（≈ 一万字），正常回答不受影响。判据/裁剪见 utils/chatLongContent.js。
 */
const expandedLongContent = ref(false)

const isLongContent = computed(() => isLongChatContent(props.message.content))
const hiddenCharCount = computed(() => hiddenChatContentLength(props.message.content))

const rendered = computed(() => renderWorkbenchMarkdown(
  clipChatContent(props.message.content, { expanded: expandedLongContent.value }),
))

// 一条消息只有在**有内容时**才占位：失败的助手回合内容为空，若照常渲染就会在对话流里
// 留下一条只有时间、没有正文的空白行（用户 2026-12-10 反馈）。
const isEmptyReply = computed(() => (
  props.message.role !== 'user'
  && !String(props.message.content || '').trim()
  && !(props.message.files?.length)
  && !(props.message.contextItems?.length)
  && !props.isStreaming
))

// 换了消息（切换会话/翻页后 id 复用）要收起展开态，避免旧消息的展开状态串到新消息上。
watch(() => props.message.id, () => { expandedLongContent.value = false })

function formatTime(ts: string) {
  if (!ts) return ''
  return formatAppTime(ts)
}

async function downloadFile(file: any) {
  await downloadProtectedFile(file)
}

function contextItemTitle(item: any) {
  const parts = [
    item?.name,
    item?.type,
    item?.tableCount ? t('{0} 张表', [item.tableCount]) : '',
    Array.isArray(item?.tables) && item.tables.length ? item.tables.join('、') : '',
  ].filter(Boolean)
  return parts.join(' · ')
}
</script>

<style scoped>
.chat-msg { display: flex; padding: 12px 0 8px; }
.chat-msg.user { justify-content: flex-end; }

/* 消息体：AI 消息用更宽的空间 */
.msg-body { max-width: 92%; min-width: 0; display: flex; flex-direction: column; }
.msg-self { align-items: flex-end; }
.msg-role-label {
  margin: 0 0 5px 2px;
  font-size: 12px;
  line-height: 16px;
  color: #94a3b8;
  font-weight: 600;
}
.msg-self .msg-role-label {
  margin: 0 2px 5px 0;
  color: #64748b;
}

/* AI 回复不再套气泡卡片（用户 2026-09-25）：内容直接铺在对话画布上，
   只有用户自己的消息保留气泡（右对齐 + 浅底），左右对比靠对齐与底色区分。 */
.msg-bubble {
  position: relative;
  max-width: 100%;
  min-width: 0;
  padding: 0;  line-height: 1.7;
  word-break: break-word;
  font-size: 14px;
  color: #1f2937;
}
/* 超长正文的「展开全文」入口（2026-09-30）：低调的文字按钮，不用左侧竖条装饰。 */
.msg-expand-long {
  margin-top: 8px;
  padding: 4px 10px;
  border: 1px solid #e2e8f0;
  border-radius: 999px;
  background: #fff;
  color: #475467;
  font-size: 12px;
  cursor: pointer;
}
.msg-expand-long:hover { background: #f8fafc; border-color: #cbd5e1; }
/* 用户消息气泡：纯色（去掉渐变，用户 2026-09-25），用系统强调色靛蓝的浅色调
   ——与左栏选中态/头像/@ 引用芯片同一套色（#4F46E5 系），不再用蓝色渐变。 */
.bubble-user {
  padding: 12px 16px;
  border: 1px solid #c7d2fe;
  border-radius: 10px;
  background: #eef2ff;
  color: #3730a3;
  overflow: hidden;
}

.msg-self .msg-text {
  color: #3730a3;
  font-weight: 520;
}
.message-context-strip,
.message-file-strip {
  margin-top: 10px;
  padding-top: 9px;
  border-top: 1px solid rgba(152, 180, 230, 0.38);
}
.message-context-strip {
  display: grid;
  gap: 9px;
}
.message-context-group {
  min-width: 0;
  display: grid;
  gap: 7px;
}
.message-file-strip-head,
.message-context-head {
  display: flex;
  align-items: center;
  gap: 6px;
  color: #65799d;
  font-size: 12px;
  line-height: 18px;
  font-weight: 600;
}
.message-file-strip-head {
  margin-bottom: 7px;
}
.message-context-summary {
  min-width: 0;
  color: #7b8eb4;
  font-size: 11px;
  font-weight: 500;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.message-context-icon {
  flex: 0 0 auto;
  width: 15px;
  height: 15px;
  color: #4664a8;
  opacity: 0.95;
}
.message-context-title {
  flex: 0 0 auto;
}
.message-file-count {
  min-width: 18px;
  height: 18px;
  padding: 0 6px;
  border-radius: 9px;
  background: rgba(79, 112, 184, 0.12);
  color: #4664a8;
  text-align: center;
  font-size: 11px;
  line-height: 18px;
}
.message-file-list {
  display: flex;
  flex-wrap: wrap;
  gap: 7px;
}
.message-context-list {
  min-width: 0;
  display: grid;
  grid-template-columns: minmax(0, 1fr);
  gap: 7px;
}
.message-file-chip {
  max-width: 248px;
  display: inline-flex;
  align-items: center;
  gap: 7px;
  min-height: 30px;
  border: 1px solid rgba(169, 194, 240, 0.74);
  border-radius: 7px;
  padding: 5px 8px;
  background: rgba(255, 255, 255, 0.76);
  color: #334b74;
  font-size: 12px;
  line-height: 18px;
  cursor: pointer;
  transition: background .16s ease, border-color .16s ease, color .16s ease, box-shadow .16s ease, transform .16s ease;
}
.message-context-chip {
  width: 100%;
  min-width: 0;
  max-width: 100%;
  display: grid;
  gap: 7px;
  min-height: 34px;
  padding: 8px 9px;
  border: 1px solid rgba(169, 194, 240, 0.74);
  border-radius: 7px;
  background: rgba(255, 255, 255, 0.72);
  color: #334b74;
  font-size: 12px;
  line-height: 18px;
}
.context-source-main {
  min-width: 0;
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
}
.context-source-name {
  min-width: 0;
  overflow-wrap: anywhere;
  font-weight: 650;
}
.context-source-type,
.context-source-summary {
  flex: 0 0 auto;
  padding: 1px 6px;
  border-radius: 999px;
  background: rgba(79, 112, 184, 0.09);
  color: #6d7f9f;
  font-size: 11px;
  line-height: 17px;
}
.context-source-table-list {
  min-width: 0;
  display: flex;
  flex-wrap: wrap;
  gap: 5px;
}
.context-source-table-tag {
  min-width: 0;
  max-width: 100%;
  padding: 2px 6px;
  border: 1px solid rgba(190, 205, 238, 0.82);
  border-radius: 6px;
  background: rgba(247, 250, 255, 0.86);
  color: #526b98;
  font-size: 11px;
  line-height: 16px;
  overflow-wrap: anywhere;
}
@media (max-width: 520px) {
  .message-context-head {
    flex-wrap: wrap;
  }
}
.message-file-chip:hover {
  background: #fff;
  border-color: rgba(92, 125, 220, 0.66);
  color: #2445a6;
  box-shadow: 0 6px 14px rgba(64, 92, 162, 0.12);
  transform: translateY(-1px);
}
.chat-msg:not(.user) .message-file-chip {
  border-color: #edf0f3;
  background: #f7f9fc;
  color: #555;
}
.chat-msg:not(.user) .message-file-chip:hover { background: var(--color-accent-soft, #eef2ff); color: #4f46e5; }
.file-name { min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.message-file-download-cue {
  flex: 0 0 auto;
  color: #7b8eb4;
  font-size: 11px;
}
.message-file-chip:hover .message-file-download-cue { color: #3155bd; }
.msg-time { font-size: 11px; color: #bbb; margin-top: 4px; padding: 0 4px; }

/* 流式光标 */
.cursor {
  display: inline-block; width: 8px; height: 16px; background: #4f46e5;
  animation: blink 0.8s infinite; vertical-align: text-bottom; margin-left: 2px; border-radius: 1px;
}
@keyframes blink { 50% { opacity: 0; } }

</style>


<style scoped>
/* 用户 2026-09-30：对齐 deepseek-harness 的**阅读口径** ——
   ①用户气泡文字改为**普通黑、不加粗**（原来是靛蓝浅底 + 深靛蓝字）；
   ②信息流正文字号统一 13px / 行高 22px（原来偏大偏松）；
   ③「我 / AI」角色前缀已从模板删除，这里再兜一层隐藏（防其它入口复用旧类）。 */
.msg-bubble.bubble-user,
.msg-bubble.bubble-user .msg-text,
.msg-bubble.bubble-user .markdown-body,
.bubble-user.markdown-body {
  color: #0f172a !important;
  font-weight: 400 !important;
}
.msg-text { font-size: 13px; line-height: 22px; }
.msg-role-label { display: none !important; }

/* 气泡内边距与段落外边距（2026-12-14）：`p` 的下边距会穿过 v-html 容器塌陷到气泡底部，
   看起来像文字下面多了一整行。气泡内只保留段间距，末段不留边距。 */
.msg-bubble .msg-text :deep(p) { margin: 0; }
.msg-bubble .msg-text :deep(p + p) { margin-top: 6px; }
.msg-bubble .msg-text :deep(ul),
.msg-bubble .msg-text :deep(ol) { margin: 4px 0; }
.bubble-user { padding: 8px 12px; }
.msg-time { margin-top: 2px; }

</style>


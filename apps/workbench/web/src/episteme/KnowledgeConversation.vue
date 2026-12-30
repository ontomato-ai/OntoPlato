<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, ref, watch } from "vue";
import { ArrowUp, ArrowUpRight, Copy, Plus, BookOpen, Check, ChevronDown, GripHorizontal, MessageSquare, Search, Share2, SlidersHorizontal, Square, Upload } from "lucide-vue-next";
import { ElMessage } from "element-plus";
import { useComposerFab, useExpandedComposerPlacement } from "@ontomato/agent-shell-ui";
import { copyText } from "@ontomato/foundation-ui/clipboard";
import KnowledgeAnswerText from "./KnowledgeAnswerText.vue";
import KnowledgeDisclosure from "./KnowledgeDisclosure.vue";
import RetrievalSettings from "./RetrievalSettings.vue";
import KnowledgeFeedbackActions from "./KnowledgeFeedbackActions.vue";
import { knowledgeAnswerSchema, knowledgeRetrievalSchema, type KnowledgeAnswer, type KnowledgeCitation } from "@ontomato/contracts/episteme";
import { randomId } from "@ontomato/contracts/random-id";
import { useEpistemeText } from "./text";
import { useKnowledgeLabels } from "./knowledge-links";
export interface InquiryTurn { id: string; question: string; answer?: KnowledgeAnswer; error?: string; cancelled?: boolean; feedback?: boolean; feedbackPending?: boolean; feedbackKind?: "helpful" | "correction" }
const props = defineProps<{
  spaceId: string; spaceTitle: string; documentCount: number;
  floating?: boolean;
  canUpload?: boolean;
  request: (path: string, body?: unknown, signal?: AbortSignal) => Promise<any>;
}>();
const emit = defineEmits<{ cite: [citation: KnowledgeCitation]; navigate: [view: string]; upload: []; completed: [turn: InquiryTurn]; selected: [id: string] }>();
const t = useEpistemeText(), { text } = useKnowledgeLabels();
const question = ref(""), turns = ref<InquiryTurn[]>([]), loading = ref(false), route = ref<"auto" | "narrative" | "fact" | "mixed">("auto"), version = ref("current");
const defaultRetrieval = () => knowledgeRetrievalSchema.parse({});
const retrieval = ref(defaultRetrieval());
const expanded = ref(false), scopeOpen = ref(false);
const placement = ref<HTMLElement | null>(null);
const conversation = ref<HTMLElement | null>(null);
const launcher = ref<HTMLButtonElement | null>(null);
const expandedFloating = computed(() => Boolean(props.floating) && expanded.value);
const { style: conversationStyle, dragging: conversationDragging, startDrag: startConversationDrag } =
  useExpandedComposerPlacement(placement, conversation, expandedFloating);
const folded = computed(() => props.floating && !expanded.value);
const { dragging: launcherDragging, style: launcherStyle, startDrag, activate } =
  useComposerFab(launcher, expand, button => button.parentElement ?? button);
const copiedTurn = ref("");
let copyTimer: ReturnType<typeof setTimeout> | undefined;
const feedbackTarget = ref<InquiryTurn>();
const feedbackReason = ref("incorrect"), feedbackComment = ref(""), feedbackError = ref("");
const feedbackReasons = computed(() => [
  { id: "incorrect", label: text("答案不准确", "Inaccurate answer") },
  { id: "citation", label: text("引用不匹配", "Mismatched sources") },
  { id: "missing", label: text("内容不完整", "Incomplete answer") },
  { id: "outdated", label: text("信息已过时", "Outdated information") },
  { id: "other", label: text("其他问题", "Other issue") },
]);
const visible = computed(() => !props.floating || expanded.value);
const modes = computed(() => [
  { value: "auto", description: text("根据问题选择合适的依据", "Choose the right evidence for your question") },
  { value: "narrative", description: text("从文档原文中查找依据", "Find supporting passages in documents") },
  { value: "fact", description: text("查询可访问的业务数据", "Query accessible business data") },
  { value: "mixed", description: text("结合文档依据与业务数据", "Combine documents with business data") },
] as const);
const scroll = ref<HTMLElement>(), input = ref<{ focus: () => void }>();
let active: AbortController | undefined;
const routeText = computed(() => t(route.value));
const versionText = computed(() => t(version.value === 'current' ? 'currentVersions' : version.value === 'history' ? 'historicalVersions' : 'allVersions'));
function sources(answer: KnowledgeAnswer) {
  const unique = new Map<string, KnowledgeCitation>();
  for (const sentence of answer.sentences) for (const source of sentence.citations) unique.set(`${source.kind}:${source.id}`, source);
  return [...unique.values()];
}
function sourceNumber(answer: KnowledgeAnswer, source: KnowledgeCitation) { return sources(answer).findIndex(item => item.kind === source.kind && item.id === source.id) + 1; }
function evidenceKind(answer: KnowledgeAnswer) {
  const kinds = new Set(sources(answer).map(source => source.kind));
  return kinds.size > 1 ? "mixed" : kinds.has("fact") ? "fact" : kinds.has("passage") ? "narrative" : "none";
}
async function copyAnswer(turn: InquiryTurn) {
  if (!turn.answer) return;
  const answer = turn.answer;
  const content = answer.sentences.map(sentence => sentence.text + sentence.citations.map(source => ` [${sourceNumber(answer, source)}]`).join("")).join("\n\n");
  const references = sources(answer).map(source => `[${sourceNumber(answer, source)}] ${source.title}`).join("\n");
  if (!await copyText([content, references].filter(Boolean).join("\n\n"))) {
    ElMessage.error(text("复制失败，请选择文本复制", "Could not copy. Select the text to copy it.")); return;
  }
  copiedTurn.value = turn.id;
  if (copyTimer) clearTimeout(copyTimer);
  copyTimer = setTimeout(() => { copiedTurn.value = ""; }, 2000);
}
async function toBottom() { await nextTick(); if (scroll.value) scroll.value.scrollTop = scroll.value.scrollHeight; }
function cancel() { active?.abort(); active = undefined; loading.value = false; }
function collapse() { expanded.value = false; scopeOpen.value = false; }
async function expand() { expanded.value = true; await toBottom(); input.value?.focus(); }
watch(() => props.floating, collapse);
function reset() { cancel(); feedbackTarget.value = undefined; turns.value = []; question.value = ""; retrieval.value = knowledgeRetrievalSchema.parse({}); void nextTick(() => input.value?.focus()); }
watch(() => props.spaceId, reset);
onBeforeUnmount(() => { cancel(); if (copyTimer) clearTimeout(copyTimer); });
function showRecord(turn: InquiryTurn) { cancel(); feedbackTarget.value = undefined; turns.value = [turn]; question.value = ""; void toBottom(); }
function startQuestion() { question.value = text("请根据当前知识空间，说明", "Using this knowledge space, explain "); input.value?.focus(); }
async function ask(value = question.value) {
  const query = value.trim();
  if (!query || !props.spaceId || loading.value) return;
  const controller = new AbortController(); active = controller;
  const turn: InquiryTurn = { id: randomId(), question: query };
  turns.value.push(turn); question.value = ""; loading.value = true; emit("selected", ""); void toBottom();
  try {
    const answer = knowledgeAnswerSchema.parse(await props.request("/answer", { space_id: props.spaceId, query, route: route.value, version_scope: version.value, ...(JSON.stringify(retrieval.value) === JSON.stringify(defaultRetrieval()) ? {} : { retrieval: retrieval.value }) }, controller.signal));
    if (active !== controller) return;
    turns.value[turns.value.length - 1] = { ...turn, id: answer.recordId ?? turn.id, answer };
    emit("completed", { ...turn, id: answer.recordId ?? turn.id, answer });
    emit("selected", answer.recordId ?? "");
  } catch (reason) {
    if (active === controller) turns.value[turns.value.length - 1] = { ...turn, error: reason instanceof Error ? reason.message : String(reason) };
  } finally {
    if (active === controller) { active = undefined; loading.value = false; void toBottom(); }
  }
}
function stop() {
  const last = turns.value.at(-1);
  if (last && !last.answer && !last.error) last.cancelled = true;
  cancel();
}
function feedback(turn: InquiryTurn, helpful: boolean) {
  if (!turn.answer?.recordId || turn.feedback || turn.feedbackPending) return;
  if (helpful) { void submitFeedback(turn, true, ""); return; }
  feedbackReason.value = "incorrect"; feedbackComment.value = ""; feedbackError.value = "";
  feedbackTarget.value = turn;
}
async function submitFeedback(turn: InquiryTurn, helpful: boolean, comment: string) {
  if (!turn.answer?.recordId || turn.feedback || turn.feedbackPending) return;
  const spaceId = props.spaceId;
  if (!turns.value.includes(turn)) return;
  turn.feedbackPending = true; feedbackError.value = "";
  try {
    await props.request("/actions/feedback", { space_id: spaceId, qa_id: turn.answer.recordId, helpful: String(helpful), comment });
    if (props.spaceId !== spaceId || !turns.value.includes(turn)) return;
    turn.feedback = true; turn.feedbackKind = helpful ? "helpful" : "correction";
    if (feedbackTarget.value === turn) feedbackTarget.value = undefined;
    ElMessage.success(t("feedbackSubmitted"));
  } catch (reason) {
    if (props.spaceId !== spaceId || !turns.value.includes(turn)) return;
    const message = reason instanceof Error ? reason.message : String(reason);
    if (!helpful && feedbackTarget.value === turn) feedbackError.value = message;
    else ElMessage.error(message);
  } finally { turn.feedbackPending = false; }
}
async function submitCorrection() {
  const turn = feedbackTarget.value;
  if (!turn) return;
  const detail = feedbackComment.value.trim();
  if (feedbackReason.value === "other" && !detail) { feedbackError.value = t("feedbackRequired"); return; }
  const reason = feedbackReasons.value.find(item => item.id === feedbackReason.value)!;
  await submitFeedback(turn, false, `[${reason.label}]${detail ? " " + detail : ""}`);
}
function onKey(event: KeyboardEvent) { if (event.key === "Enter" && !event.shiftKey && !event.isComposing) { event.preventDefault(); if (!loading.value) void ask(); } }
defineExpose({ reset, showRecord, collapse, focus: () => input.value?.focus() });
</script>
<template>
  <div ref="placement" class="inquiry-placement" :class="{ 'is-floating': expandedFloating }">
  <section ref="conversation" class="knowledge-conversation" :class="{ 'has-turns': turns.length, floating, expanded: expandedFloating, placed: Boolean(conversationStyle), dragging: conversationDragging }" :style="folded ? launcherStyle : conversationStyle" :aria-label="t('answerMode')">
    <button v-if="folded" ref="launcher" type="button" class="inquiry-launcher" :class="{ dragging: launcherDragging }" :aria-label="text('展开知识问答', 'Open knowledge inquiry')" :aria-expanded="false" @pointerdown="startDrag" @click="activate"><MessageSquare :size="20" aria-hidden="true" /><span v-if="loading" class="launcher-working" /></button>
    <header v-show="visible" class="conversation-heading"><div class="conversation-heading-title"><span v-if="expandedFloating" class="inquiry-drag" aria-hidden="true" @pointerdown="startConversationDrag"><GripHorizontal :size="16" /></span><span v-if="turns.length && !floating" data-application-identity-host="conversation" /><span><MessageSquare :size="15" />{{ text('知识问答', 'Knowledge inquiry') }}</span></div><div class="conversation-heading-actions"><button class="conversation-space" :data-tooltip="t('documents')" @click="emit('navigate', 'documents')"><BookOpen :size="14" /><span>{{ spaceTitle }}</span></button><button v-if="floating" type="button" class="inquiry-fold" :aria-label="text('收起知识问答', 'Collapse knowledge inquiry')" :aria-expanded="true" @click="collapse"><ChevronDown :size="18" /></button></div></header>
    <div v-show="visible && (!floating || turns.length > 0)" ref="scroll" class="conversation-scroll" :aria-busy="loading">
      <div v-if="!turns.length && !floating" class="conversation-welcome">
        <div class="welcome-brand">
          <span class="welcome-mark" aria-hidden="true"><BookOpen :size="24" :stroke-width="1.6" /></span>
          <div class="welcome-brand-copy">
            <div data-application-identity-host="welcome" class="welcome-identity" />
            <p class="welcome-eyebrow">{{ t('app') }}</p>
          </div>
        </div>
        <h1>{{ text('让知识，成为有据可循的答案', 'Turn knowledge into answers you can verify') }}</h1>
        <p class="welcome-description">{{ text('围绕业务问题查找依据，沿着文档与本体关系探索，回到原文核对每一个结论。', 'Ask a business question, explore connections, and trace every finding back to its source.') }}</p>
        <div class="welcome-scope"><BookOpen :size="14" /><span>{{ spaceTitle }}</span><i /><span>{{ text(`${documentCount} 份生效文档`, `${documentCount} active documents`) }}</span></div>
        <div class="knowledge-starters">
          <button @click="startQuestion"><Search :size="18" /><strong>{{ text('带着问题找依据', 'Find supporting evidence') }}</strong><span>{{ text('从制度、记录与业务事实中查证', 'Look across documents and business facts') }}</span></button>
          <button @click="emit('navigate', 'graph')"><Share2 :size="18" /><strong>{{ text('沿着关系探索', 'Explore connections') }}</strong><span>{{ text('发现文档与业务对象的联系', 'See how documents and objects connect') }}</span></button>
          <button :disabled="canUpload === false" @click="emit('upload')"><Upload :size="18" /><strong>{{ text('让新资料加入知识', 'Bring in new knowledge') }}</strong><span>{{ text('导入文档，提取可追溯的证据', 'Add documents and extract evidence') }}</span></button>
        </div>
      </div>
      <div v-else class="conversation-turns">
        <article v-for="(turn, turnIndex) in turns" :key="turn.id" class="inquiry-turn">
          <div class="inquiry-question">{{ turn.question }}</div>
          <div class="inquiry-answer">
            <div class="answer-byline"><BookOpen :size="16" /><strong>{{ text('致知', 'Episteme') }}</strong><span v-if="turn.answer" :data-source-kind="evidenceKind(turn.answer)">{{ evidenceKind(turn.answer) === 'none' ? text('暂无可引用依据', 'No cited evidence') : t(evidenceKind(turn.answer) as 'narrative' | 'fact' | 'mixed') }}</span></div>
            <div v-if="loading && turnIndex === turns.length - 1" class="answer-pending" role="status"><span class="working-dot" />{{ text('正在检索依据并整理回答…', 'Finding evidence and preparing an answer…') }}</div>
            <div v-else-if="turn.error" class="answer-error" role="alert"><p>{{ turn.error }}</p><el-button text type="primary" :disabled="loading" @click="ask(turn.question)">{{ text('重新提问', 'Try again') }}</el-button></div>
            <p v-else-if="turn.cancelled" class="answer-note">{{ text('已停止本次等待，可重新提问。', 'Stopped waiting. You can ask again.') }}</p>
            <template v-else-if="turn.answer">
              <p v-if="turn.answer.status !== 'answered'" class="answer-note" role="status">{{ t(turn.answer.status === 'partial' ? 'partialAnswer' : 'insufficientAnswer') }}</p>
              <div class="answer-body">
                <div v-for="(sentence, index) in turn.answer.sentences" :key="index" class="inquiry-sentence"><KnowledgeAnswerText :content="sentence.text" :citations="sentence.citations.map(source => ({ source, number: sourceNumber(turn.answer!, source) }))" @cite="emit('cite', $event)" /></div>
              </div>
              <footer class="answer-footer">
                <details v-if="sources(turn.answer).length" class="answer-sources"><summary><BookOpen :size="13" />{{ text(`查看全部依据 · ${sources(turn.answer).length}`, `View all sources · ${sources(turn.answer).length}`) }}<ChevronDown :size="13" /></summary><ol><li v-for="source in sources(turn.answer)" :key="source.kind + source.id"><button type="button" :disabled="source.availability === 'deleted'" @click="emit('cite', source)"><span class="source-number">{{ sourceNumber(turn.answer, source) }}</span><span class="source-title">{{ source.title }}<small>{{ source.availability === 'deleted' ? text('来源已删除', 'Source deleted') : source.kind === 'fact' ? t('fact') : t('narrative') }}</small></span><ArrowUpRight :size="13" /></button></li></ol></details>
                <div class="answer-actions">
                  <button type="button" class="answer-action" :data-tooltip="text('复制回答', 'Copy answer')" :aria-label="text('复制回答', 'Copy answer')" @click="copyAnswer(turn)"><Check v-if="copiedTurn === turn.id" :size="14" /><Copy v-else :size="14" /><span>{{ copiedTurn === turn.id ? text('已复制', 'Copied') : text('复制', 'Copy') }}</span></button>
                  <KnowledgeFeedbackActions v-if="turn.answer.recordId" :disabled="turn.feedbackPending" :received="turn.feedback" :kind="turn.feedbackKind" @feedback="feedback(turn, $event)" />
                </div>
              </footer>
            </template>
          </div>
        </article>
      </div>
    </div>
    <el-dialog :model-value="!!feedbackTarget" :title="t('sendFeedback')" width="min(480px, 94vw)" append-to-body destroy-on-close :close-on-click-modal="false" :close-on-press-escape="!feedbackTarget?.feedbackPending" :show-close="!feedbackTarget?.feedbackPending" @update:model-value="(value: boolean) => { if (!value) feedbackTarget = undefined; }">
      <div class="inquiry-correction">
        <p class="correction-question">{{ feedbackTarget?.question }}</p>
        <p class="correction-label">{{ text('这条回答有什么问题？', 'What needs correcting?') }}</p>
        <div class="correction-reasons" role="group" :aria-label="text('反馈原因', 'Feedback reason')"><button v-for="reason in feedbackReasons" :key="reason.id" type="button" :aria-pressed="feedbackReason === reason.id" :disabled="feedbackTarget?.feedbackPending" @click="feedbackReason = reason.id">{{ reason.label }}</button></div>
        <el-input v-model="feedbackComment" type="textarea" :rows="3" maxlength="3800" show-word-limit :disabled="feedbackTarget?.feedbackPending" :aria-label="text('补充说明', 'Additional details')" :placeholder="feedbackReason === 'other' ? text('请说明需要核对的问题（必填）', 'Describe the issue to review (required)') : text('补充说明或正确依据（选填）', 'Add details or the correct source (optional)')" />
        <p class="correction-hint">{{ text('反馈将进入知识治理的审阅队列，不会直接修改原文或业务数据。', 'Feedback goes to the knowledge review queue without changing source documents or business data.') }}</p>
        <el-alert v-if="feedbackError" :title="feedbackError" type="error" :closable="false" />
      </div>
      <template #footer><el-button :disabled="feedbackTarget?.feedbackPending" @click="feedbackTarget = undefined">{{ t('cancel') }}</el-button><el-button type="primary" :loading="feedbackTarget?.feedbackPending" :disabled="feedbackReason === 'other' && !feedbackComment.trim()" @click="submitCorrection">{{ t('submitFeedback') }}</el-button></template>
    </el-dialog>
    <div v-show="visible" class="composer-area">
      <form class="knowledge-composer" @submit.prevent="ask()">
        <el-input ref="input" v-model="question" type="textarea" :autosize="{ minRows: floating ? 1 : 2, maxRows: 6 }" maxlength="4000" resize="none" :disabled="!spaceId" :aria-label="t('query')" :placeholder="text('提出你的问题，例如：这项制度有哪些要求？', 'Ask a question, for example: What does this policy require?')" @keydown="onKey" />
        <div class="composer-toolbar">
          <div class="composer-options">
            <button type="button" :disabled="!spaceId || canUpload === false" :data-tooltip="t('upload')" :aria-label="t('upload')" @click="emit('upload')"><Plus :size="17" /></button>
            <el-popover v-model:visible="scopeOpen" trigger="click" :width="320" placement="top-start" popper-class="knowledge-scope-popover">
              <template #reference><button type="button" class="scope-toggle" :aria-label="t('answerRoute')" :aria-expanded="scopeOpen"><SlidersHorizontal :size="14" /><span>{{ routeText }}</span><ChevronDown :size="12" /></button></template>
              <div class="inquiry-scope-form">
                <fieldset class="scope-modes"><legend>{{ t('answerRoute') }}</legend><label v-for="mode in modes" :key="mode.value" class="scope-mode" :class="{ selected: route === mode.value }"><input v-model="route" type="radio" name="knowledge-answer-mode" :value="mode.value" /><span><strong>{{ t(mode.value) }}</strong><small>{{ mode.description }}</small></span><Check v-if="route === mode.value" :size="16" aria-hidden="true" /></label></fieldset>
                <fieldset v-if="route !== 'fact'" class="scope-versions">
                  <legend>{{ t('versionScope') }}</legend>
                  <el-select v-model="version" class="scope-version-select" :aria-label="t('versionScope')">
                    <el-option v-for="option in ['current', 'history', 'all'] as const" :key="option" :value="option" :label="t(option === 'current' ? 'currentVersions' : option === 'history' ? 'historicalVersions' : 'allVersions')" />
                  </el-select>
                  <KnowledgeDisclosure class="scope-retrieval" :title="text('检索设置', 'Retrieval settings')"><RetrievalSettings v-model="retrieval" /></KnowledgeDisclosure>
                </fieldset>
              </div>
            </el-popover>
            <span v-if="route !== 'fact'" class="composer-version">{{ versionText }}</span>
          </div>
          <button v-if="loading" type="button" class="send-question" :aria-label="text('停止等待', 'Stop waiting')" @click="stop"><Square :size="15" fill="currentColor" /></button><button v-else type="submit" class="send-question" :disabled="!spaceId || !question.trim()" :aria-label="t('ask')"><ArrowUp :size="18" /></button>
        </div>
      </form>
      <p class="composer-hint">{{ text('回答基于所选知识空间与可访问的业务事实，请结合引用核对。', 'Answers use this knowledge space and accessible business facts. Check the cited evidence.') }}</p>
    </div>
  </section>
  </div>
</template>
<style scoped>
.answer-sources button:disabled { color: var(--el-text-color-placeholder); cursor: not-allowed; }
.inquiry-placement { display: contents; }
.inquiry-placement.is-floating { display: block; position: absolute; z-index: 12; inset-inline: var(--page-gutter); bottom: var(--shell-composer-foot); pointer-events: none; }
.knowledge-conversation { container-type: inline-size; display: flex; flex: 1; flex-direction: column; min-height: 0; min-width: 0; background: var(--el-bg-color); }
.conversation-heading { display: flex; align-items: center; justify-content: space-between; gap: var(--spacing-md); padding: var(--spacing-lg) var(--spacing-xl); min-height: 28px; flex-shrink: 0; font-size: var(--text-sm); color: var(--el-text-color-secondary); }
.conversation-heading-title, .conversation-heading-title > span, .conversation-heading-actions, .conversation-heading-actions > button { display: flex; gap: var(--spacing-sm); align-items: center; min-width: 0; }
.conversation-heading-title { flex-wrap: wrap; gap: var(--spacing-md); }
.conversation-heading-title > [data-application-identity-host="conversation"] { padding: 0; }
.conversation-heading-actions { max-width: 60%; }
.conversation-heading-actions > button { border: 0; background: transparent; color: inherit; font: inherit; font-size: var(--text-xs); cursor: pointer; }
.conversation-space > span { white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.conversation-space > svg { flex-shrink: 0; }
.inquiry-fold { flex-shrink: 0; justify-content: center; width: 28px; height: 28px; border-radius: var(--radius-sm); }
.inquiry-fold:hover { background: var(--el-fill-color-light); }
.knowledge-conversation.floating { position: absolute; z-index: 12; inset-inline-end: var(--page-gutter); bottom: var(--shell-composer-fab-foot); width: 44px; height: 44px; flex: none; background: transparent; }
.knowledge-conversation.floating.expanded { box-sizing: border-box; left: 50%; right: auto; bottom: 0; transform: translateX(-50%); width: min(760px, 100%); height: auto; max-height: min(640px, calc(100cqh - var(--shell-composer-foot))); border: 1px solid var(--el-border-color); border-radius: var(--radius-lg); background: var(--el-bg-color); box-shadow: var(--elevation-overlay); overflow: hidden; pointer-events: auto; }
.knowledge-conversation.floating.expanded.placed { left: auto; transform: none; }
.conversation-heading-title > .inquiry-drag { justify-content: center; flex: none; width: var(--control-height-sm); height: var(--control-height-sm); border-radius: var(--radius-md); cursor: grab; touch-action: none; user-select: none; }
.inquiry-drag:hover, .knowledge-conversation.dragging .inquiry-drag { background: var(--el-fill-color); }
.knowledge-conversation.dragging .inquiry-drag { cursor: grabbing; }
.inquiry-launcher { display: grid; place-items: center; position: relative; flex-shrink: 0; width: 44px; height: 44px; padding: 0; border: 1px solid color-mix(in srgb, var(--on-primary) 22%, var(--el-color-primary)); border-radius: var(--radius-full); background: var(--el-color-primary); color: var(--on-primary); box-shadow: 0 0 0 2px color-mix(in srgb, var(--el-bg-color) 88%, transparent), 0 6px 18px color-mix(in srgb, var(--el-color-primary) 34%, rgba(0, 0, 0, .2)); cursor: grab; touch-action: none; transition: background-color var(--transition-fast), transform var(--transition-fast); }
.inquiry-launcher:hover { background: var(--brand-primary-hover); transform: translateY(-1px); }
.inquiry-launcher.dragging { cursor: grabbing; transform: none; }
.launcher-working { position: absolute; top: 2px; right: 2px; width: 7px; height: 7px; border: 2px solid var(--el-bg-color); border-radius: var(--radius-full); background: var(--el-color-success); }
.floating .conversation-heading { padding: var(--spacing-sm) var(--spacing-lg); border-bottom: 1px solid var(--el-border-color-lighter); }
.floating .conversation-scroll { flex: 0 1 auto; padding: var(--spacing-lg); }
.floating .composer-area { padding: var(--spacing-md); }
.floating .composer-hint { margin-bottom: 0; }
.floating .inquiry-question { font-size: var(--text-sm); }
.floating .inquiry-answer { margin-top: var(--spacing-lg); }
.conversation-scroll { flex: 0 1 auto; padding: var(--spacing-lg); }
.floating .composer-area { padding: var(--spacing-md); }
.floating .composer-hint { margin-bottom: 0; }
.floating .inquiry-question { font-size: var(--text-sm); }
.floating .inquiry-answer { margin-top: var(--spacing-md); }
.conversation-scroll { flex: 1; min-height: 0; overflow-y: auto; overscroll-behavior: contain; padding: var(--spacing-xl); display: flex; flex-direction: column; }
.conversation-welcome { width: 100%; max-width: 720px; margin: auto; padding-block: var(--spacing-2xl); box-sizing: border-box; }
.welcome-brand { display: flex; align-items: center; gap: var(--spacing-md); margin-bottom: var(--spacing-xl); }
.welcome-mark { display: grid; place-items: center; flex: none; width: 48px; height: 48px; border-radius: var(--radius-md); color: var(--el-color-primary); background: var(--el-color-primary-light-9); }
.welcome-brand-copy { display: flex; flex-direction: column; gap: var(--spacing-xs); min-width: 0; }
.welcome-eyebrow { font-size: var(--text-xs); line-height: var(--leading-xs); color: var(--el-text-color-secondary); margin: 0; }
.conversation-welcome h1 { font-size: var(--text-xl); font-weight: var(--font-medium); line-height: var(--leading-xl); margin: 0 0 var(--spacing-md); text-wrap: balance; }
.welcome-description { max-width: 520px; margin: 0; color: var(--el-text-color-secondary); font-size: var(--text-sm); line-height: var(--leading-reading); }
.welcome-scope { display: flex; align-items: center; gap: var(--spacing-sm); margin-top: var(--spacing-xl); color: var(--el-text-color-secondary); font-size: var(--text-xs); flex-wrap: wrap; }
.welcome-scope i { height: 10px; width: 1px; background: var(--el-border-color); }
.knowledge-starters { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: var(--spacing-md); margin-top: var(--spacing-2xl); }
.knowledge-starters > button { display: flex; flex-direction: column; align-items: flex-start; gap: var(--spacing-sm); padding: var(--spacing-lg); background: transparent; border: 1px solid var(--el-border-color-lighter); border-radius: var(--radius-md); color: inherit; text-align: start; font: inherit; cursor: pointer; }
.knowledge-starters > button:hover { border-color: var(--el-border-color); background: var(--el-fill-color-lighter); }
.knowledge-starters svg { color: var(--el-text-color-secondary); margin-bottom: var(--spacing-sm); }
.knowledge-starters strong { font-size: var(--text-sm); font-weight: var(--font-medium); line-height: var(--leading-base); }
.knowledge-starters span { font-size: var(--text-xs); color: var(--el-text-color-secondary); line-height: var(--leading-base); }
.conversation-turns { width: 100%; max-width: 740px; margin: 0 auto; }
.inquiry-turn + .inquiry-turn { margin-top: var(--spacing-2xl); }
.inquiry-question { margin-inline-start: auto; max-width: 88%; width: fit-content; padding: var(--spacing-md) var(--spacing-lg); background: var(--el-fill-color-light); border-radius: var(--radius-lg); white-space: pre-wrap; overflow-wrap: anywhere; font-size: var(--text-reading); line-height: var(--leading-reading); }
.inquiry-answer { margin-top: 24px; }
.answer-byline { display: flex; gap: 8px; align-items: center; font-size: var(--text-sm); margin-bottom: 12px; }
.answer-byline svg { color: var(--brand-link, var(--el-color-primary)); }
.answer-byline strong { font-weight: var(--font-medium); }
.answer-byline span { color: var(--el-text-color-secondary); font-size: var(--text-xs); }
.answer-body { display: flex; flex-direction: column; gap: var(--spacing-md); }
.inquiry-sentence { font-size: var(--text-reading); }
.inquiry-sentence:first-child { font-weight: var(--font-medium); }
.answer-footer { display: flex; align-items: flex-start; justify-content: space-between; gap: 12px; margin-top: 16px; padding-top: 10px; border-top: 1px solid var(--el-border-color-lighter); font-size: var(--text-xs); color: var(--el-text-color-secondary); }
.answer-sources { flex: 1; min-width: 0; }
.answer-sources summary { display: flex; align-items: center; gap: 6px; width: fit-content; min-height: 28px; cursor: pointer; list-style: none; }
.answer-sources summary::-webkit-details-marker { display: none; }
.answer-sources[open] summary > svg:last-child { transform: rotate(180deg); }
.answer-sources ol { list-style: none; margin: 8px 0 0; padding: 0; }
.answer-sources li + li { margin-top: 4px; }
.answer-sources li button { display: flex; align-items: center; gap: 8px; width: 100%; padding: 8px; background: var(--el-fill-color-lighter); border: 0; border-radius: var(--radius-sm); color: var(--el-text-color-regular); font: inherit; text-align: start; cursor: pointer; }
.answer-sources li button:hover { background: var(--el-fill-color-light); }
.source-number { display: grid; place-items: center; width: 20px; height: 20px; flex-shrink: 0; border: 1px solid var(--el-border-color-lighter); border-radius: 5px; color: var(--el-text-color-secondary); }
.source-title { flex: 1; min-width: 0; overflow-wrap: anywhere; }
.source-title small { display: block; margin-top: 2px; color: var(--el-text-color-secondary); font-size: 11px; }
.answer-actions { display: flex; align-items: center; justify-content: flex-end; flex-wrap: wrap; gap: 2px; flex-shrink: 0; }
.answer-action { display: inline-flex; align-items: center; gap: 5px; min-height: 28px; padding: 4px 7px; border: 0; border-radius: var(--radius-sm); background: transparent; color: var(--el-text-color-secondary); font: inherit; font-size: var(--text-xs); cursor: pointer; }
.answer-action:hover:not(:disabled) { color: var(--el-text-color-primary); background: var(--el-fill-color-light); }
.answer-action:disabled { opacity: .5; cursor: wait; }
.inquiry-correction { display: flex; flex-direction: column; gap: 14px; }
.correction-question { margin: 0; padding: 10px 12px; border-radius: var(--radius-sm); background: var(--el-fill-color-lighter); color: var(--el-text-color-secondary); font-size: var(--text-sm); line-height: 1.6; max-height: 100px; overflow-y: auto; }
.correction-label { margin: 0; color: var(--el-text-color-primary); font-size: var(--text-sm); }
.correction-reasons { display: flex; flex-wrap: wrap; gap: 8px; }
.correction-reasons button { padding: 6px 10px; border: 1px solid var(--el-border-color); border-radius: var(--radius-sm); color: var(--el-text-color-regular); background: var(--el-bg-color); font: inherit; font-size: var(--text-xs); cursor: pointer; }
.correction-reasons button[aria-pressed="true"] { color: var(--el-color-primary); border-color: var(--el-color-primary); background: var(--el-color-primary-light-9); }
.correction-reasons button:focus-visible { outline: 2px solid var(--el-color-primary); outline-offset: 2px; }
.correction-hint { margin: 0; font-size: var(--text-xs); line-height: 1.6; color: var(--el-text-color-secondary); }
.answer-note, .answer-pending, .answer-error { color: var(--el-text-color-secondary); font-size: var(--text-sm); line-height: var(--leading-reading); }
.answer-pending { display: flex; align-items: center; gap: var(--spacing-sm); }
.working-dot { width: 6px; height: 6px; border-radius: 50%; background: var(--el-color-primary); animation: inquiry-pulse 1.5s ease-in-out infinite; }
.composer-area { width: 100%; max-width: 788px; box-sizing: border-box; margin-inline: auto; padding: var(--spacing-lg) var(--spacing-xl) var(--spacing-md); flex-shrink: 0; }
.knowledge-composer { border: 1px solid var(--el-border-color); border-radius: var(--radius-lg); padding: var(--spacing-md); background: var(--el-bg-color); box-shadow: var(--el-box-shadow-lighter); }
.knowledge-composer:focus-within { border-color: var(--el-color-primary); }
.knowledge-composer :deep(.el-textarea__inner) { padding: var(--spacing-xs); background: transparent; font-size: var(--text-sm); line-height: var(--leading-base); }
:global(html:root .knowledge-composer .el-textarea textarea.el-textarea__inner) { border: 0; outline: none; box-shadow: none; border-radius: 0; background: transparent; }
.composer-toolbar, .composer-options { display: flex; align-items: center; gap: var(--spacing-sm); min-width: 0; }
.composer-toolbar { justify-content: space-between; margin-top: var(--spacing-sm); }
.composer-options > button { display: inline-flex; align-items: center; justify-content: center; gap: var(--spacing-xs); padding: var(--spacing-xs); min-height: 28px; min-width: 28px; border: 0; border-radius: var(--radius-sm); background: transparent; font: inherit; font-size: var(--text-xs); color: var(--el-text-color-secondary); cursor: pointer; }
.composer-options > button:hover { background: var(--el-fill-color-light); }
.composer-version { color: var(--el-text-color-placeholder); font-size: var(--text-xs); white-space: nowrap; }
:global(html:root .el-popover.knowledge-scope-popover) { box-sizing: border-box; max-width: calc(100vw - var(--spacing-xl)); max-height: min(540px, calc(100dvh - var(--spacing-2xl))); overflow-y: auto; padding: var(--spacing-md); border-radius: var(--radius-md); }
.inquiry-scope-form { display: flex; flex-direction: column; gap: var(--spacing-lg); }
.inquiry-scope-form fieldset { min-width: 0; padding: 0; margin: 0; border: 0; }
.inquiry-scope-form legend { margin-bottom: var(--spacing-sm); padding: 0 var(--spacing-sm); color: var(--el-text-color-secondary); font-size: var(--text-xs); line-height: var(--leading-base); }
.scope-modes { display: flex; flex-direction: column; gap: var(--spacing-xs); }
.scope-mode { position: relative; display: flex; align-items: center; gap: var(--spacing-sm); min-height: 48px; padding: var(--spacing-sm); border-radius: var(--radius-sm); cursor: pointer; }
.scope-mode > span { display: flex; flex: 1; min-width: 0; flex-direction: column; gap: 2px; }
.scope-mode strong { color: var(--el-text-color-primary); font-size: var(--text-sm); font-weight: var(--font-medium); line-height: var(--leading-base); }
.scope-mode small { color: var(--el-text-color-secondary); font-size: var(--text-xs); line-height: var(--leading-base); }
.scope-mode > svg { flex-shrink: 0; color: var(--el-color-primary); }
.scope-mode:hover { background: var(--shell-panel-hover, var(--el-fill-color-light)); }
.scope-mode.selected { background: var(--shell-panel-selected, var(--el-fill-color)); }
.inquiry-scope-form input[type=radio] { position: absolute; width: 1px; height: 1px; opacity: 0; }
.inquiry-scope-form label:focus-within { outline: 2px solid var(--el-color-primary); outline-offset: 1px; }
.inquiry-scope-form .scope-versions { padding-top: var(--spacing-md); border-top: 1px solid var(--el-border-color-lighter); }
.scope-versions legend { float: left; width: 100%; box-sizing: border-box; }
.scope-version-select { clear: both; width: 100%; }
.scope-retrieval { margin-top: var(--spacing-sm); }
.send-question { width: 32px; height: 32px; border-radius: var(--radius-full, 50%); border: 0; display: flex; align-items: center; justify-content: center; background: var(--el-text-color-primary); color: var(--el-bg-color); cursor: pointer; flex-shrink: 0; }
.send-question:disabled { opacity: .3; cursor: not-allowed; }
.composer-hint { margin: var(--spacing-sm) 0 0; text-align: center; font-size: var(--text-xs); color: var(--el-text-color-secondary); line-height: var(--leading-base); }
button:focus-visible, summary:focus-visible { outline: 2px solid var(--el-color-primary); outline-offset: 2px; }
@keyframes inquiry-pulse { 50% { opacity: .35; } }
@media (prefers-reduced-motion: reduce) { .working-dot { animation: none; } .inquiry-launcher { transition: none; } .inquiry-launcher:hover { transform: none; } }
@container (max-width: 900px) { .knowledge-starters { grid-template-columns: 1fr; } .knowledge-starters > button { display: grid; grid-template-columns: 20px 1fr; column-gap: var(--spacing-md); } .knowledge-starters svg { grid-row: span 2; margin: 0; } .conversation-welcome h1 { font-size: var(--text-title); line-height: var(--leading-title); } }
@container (max-width: 540px) { .answer-footer { flex-direction: column; gap: 6px; } .answer-actions { justify-content: flex-start; } .conversation-heading { padding-inline: var(--spacing-lg); } .conversation-scroll { padding: var(--spacing-lg); } .composer-area { padding-inline: var(--spacing-lg); } .composer-version { display: none; } }
</style>

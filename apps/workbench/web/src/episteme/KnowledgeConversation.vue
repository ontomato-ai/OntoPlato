<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, ref, watch } from "vue";
import { ArrowUp, ArrowUpRight, Plus, BookOpen, Check, ChevronDown, FileText, MessageSquare, Search, Share2, SlidersHorizontal, Square, Upload } from "lucide-vue-next";
import { ElMessage, ElMessageBox } from "element-plus";
import { MarkdownView } from "@ontomato/foundation-ui/markdown";
import { knowledgeAnswerSchema, type KnowledgeAnswer, type KnowledgeCitation } from "@ontomato/contracts/episteme";
import { randomId } from "@ontomato/contracts/random-id";
import { useEpistemeText } from "./text";
import { useKnowledgeLabels } from "./knowledge-links";
export interface InquiryTurn { id: string; question: string; answer?: KnowledgeAnswer; error?: string; cancelled?: boolean; feedback?: boolean }
const props = defineProps<{
  spaceId: string; spaceTitle: string; documentCount: number;
  floating?: boolean;
  request: (path: string, body?: unknown, signal?: AbortSignal) => Promise<any>;
}>();
const emit = defineEmits<{ cite: [citation: KnowledgeCitation]; navigate: [view: string]; upload: []; completed: [turn: InquiryTurn]; selected: [id: string] }>();
const t = useEpistemeText(), { text } = useKnowledgeLabels();
const question = ref(""), turns = ref<InquiryTurn[]>([]), loading = ref(false), route = ref<"auto" | "narrative" | "fact" | "mixed">("auto"), version = ref("current");
const expanded = ref(false), scopeOpen = ref(false);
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
async function toBottom() { await nextTick(); if (scroll.value) scroll.value.scrollTop = scroll.value.scrollHeight; }
function cancel() { active?.abort(); active = undefined; loading.value = false; }
function collapse() { expanded.value = false; scopeOpen.value = false; }
async function expand() { expanded.value = true; await toBottom(); input.value?.focus(); }
watch(() => props.floating, collapse);
function reset() { cancel(); turns.value = []; question.value = ""; void nextTick(() => input.value?.focus()); }
watch(() => props.spaceId, reset);
onBeforeUnmount(cancel);
function showRecord(turn: InquiryTurn) { cancel(); turns.value = [turn]; question.value = ""; void toBottom(); }
function startQuestion() { question.value = text("请根据当前知识库，说明", "Using this knowledge space, explain "); input.value?.focus(); }
async function ask(value = question.value) {
  const query = value.trim();
  if (!query || !props.spaceId || loading.value) return;
  const controller = new AbortController(); active = controller;
  const turn: InquiryTurn = { id: randomId(), question: query };
  turns.value.push(turn); question.value = ""; loading.value = true; emit("selected", ""); void toBottom();
  try {
    const answer = knowledgeAnswerSchema.parse(await props.request("/answer", { space_id: props.spaceId, query, route: route.value, version_scope: version.value }, controller.signal));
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
async function feedback(turn: InquiryTurn, helpful: boolean) {
  if (!turn.answer?.recordId || turn.feedback) return;
  const spaceId = props.spaceId;
  let comment = "";
  if (!helpful) {
    try {
      const result = await ElMessageBox.prompt(t("feedbackPrompt"), t("sendFeedback"), { inputType: "textarea", confirmButtonText: t("submitFeedback"), cancelButtonText: t("cancel"), inputValidator: value => !value?.trim() || value.length > 4000 ? t("feedbackRequired") : true });
      comment = result.value.trim();
    } catch { return; }
  }
  if (props.spaceId !== spaceId || !turns.value.includes(turn)) return;
  turn.feedback = true;
  try { await props.request("/actions/feedback", { space_id: spaceId, qa_id: turn.answer.recordId, helpful: String(helpful), comment }); ElMessage.success(t("feedbackSubmitted")); }
  catch (reason) { turn.feedback = false; ElMessage.error(reason instanceof Error ? reason.message : String(reason)); }
}
function onKey(event: KeyboardEvent) { if (event.key === "Enter" && !event.shiftKey && !event.isComposing) { event.preventDefault(); if (!loading.value) void ask(); } }
defineExpose({ reset, showRecord, collapse, focus: () => input.value?.focus() });
</script>
<template>
  <section class="knowledge-conversation" :class="{ 'has-turns': turns.length, floating, expanded: floating && expanded }" :aria-label="t('answerMode')">
    <button v-if="floating && !expanded" type="button" class="inquiry-launcher" :aria-label="text('展开知识问答', 'Open knowledge inquiry')" :aria-expanded="false" @click="expand"><MessageSquare :size="20" /><span v-if="loading" class="launcher-working" /></button>
    <header v-show="visible" class="conversation-heading"><span><MessageSquare :size="15" />{{ text('知识问答', 'Knowledge inquiry') }}</span><div class="conversation-heading-actions"><button class="conversation-space" :title="t('documents')" @click="emit('navigate', 'documents')"><BookOpen :size="14" /><span>{{ spaceTitle }}</span></button><button v-if="floating" type="button" class="inquiry-fold" :aria-label="text('收起知识问答', 'Collapse knowledge inquiry')" :aria-expanded="true" @click="collapse"><ChevronDown :size="18" /></button></div></header>
    <div v-show="visible && (!floating || turns.length > 0)" ref="scroll" class="conversation-scroll" :aria-busy="loading">
      <div v-if="!turns.length && !floating" class="conversation-welcome">
        <BookOpen class="welcome-mark" :size="28" :stroke-width="1.5" />
        <p class="welcome-eyebrow">{{ text('从资料到理解', 'FROM SOURCES TO UNDERSTANDING') }}</p>
        <h1>{{ text('让知识，成为有据可循的答案', 'Turn knowledge into answers you can verify') }}</h1>
        <p class="welcome-description">{{ text('围绕业务问题查找依据，沿着文档与本体关系探索，回到原文核对每一个结论。', 'Ask a business question, explore connections, and trace every finding back to its source.') }}</p>
        <div class="welcome-scope"><BookOpen :size="14" /><span>{{ spaceTitle }}</span><i /><span>{{ text(`${documentCount} 份生效文档`, `${documentCount} active documents`) }}</span></div>
        <div class="knowledge-starters">
          <button @click="startQuestion"><Search :size="18" /><strong>{{ text('带着问题找依据', 'Find supporting evidence') }}</strong><span>{{ text('从制度、记录与业务事实中查证', 'Look across documents and business facts') }}</span></button>
          <button @click="emit('navigate', 'graph')"><Share2 :size="18" /><strong>{{ text('沿着关系探索', 'Explore connections') }}</strong><span>{{ text('发现文档与业务对象的联系', 'See how documents and objects connect') }}</span></button>
          <button @click="emit('upload')"><Upload :size="18" /><strong>{{ text('让新资料加入知识', 'Bring in new knowledge') }}</strong><span>{{ text('导入文档，提取可追溯的证据', 'Add documents and extract evidence') }}</span></button>
        </div>
      </div>
      <div v-else class="conversation-turns">
        <article v-for="(turn, turnIndex) in turns" :key="turn.id" class="inquiry-turn">
          <div class="inquiry-question">{{ turn.question }}</div>
          <div class="inquiry-answer">
            <div class="answer-byline"><BookOpen :size="16" /><strong>{{ text('致知', 'Episteme') }}</strong><span v-if="turn.answer">{{ t(turn.answer.route) }}</span></div>
            <div v-if="loading && turnIndex === turns.length - 1" class="answer-pending" role="status"><span class="working-dot" />{{ text('正在检索依据并整理回答…', 'Finding evidence and preparing an answer…') }}</div>
            <div v-else-if="turn.error" class="answer-error" role="alert"><p>{{ turn.error }}</p><el-button text type="primary" :disabled="loading" @click="ask(turn.question)">{{ text('重新提问', 'Try again') }}</el-button></div>
            <p v-else-if="turn.cancelled" class="answer-note">{{ text('已停止本次等待，可重新提问。', 'Stopped waiting. You can ask again.') }}</p>
            <template v-else-if="turn.answer">
              <p v-if="turn.answer.status !== 'answered'" class="answer-note" role="status">{{ t(turn.answer.status === 'partial' ? 'partialAnswer' : 'insufficientAnswer') }}</p>
              <div v-for="(sentence, index) in turn.answer.sentences" :key="index" class="inquiry-sentence"><MarkdownView :content="sentence.text" /><div class="sentence-citations"><button v-for="source in sentence.citations" :key="source.kind + source.id" :title="source.title" :aria-label="`${t('openSource')} ${source.title}`" @click="emit('cite', source)">{{ sourceNumber(turn.answer, source) }}<ArrowUpRight :size="10" /></button></div></div>
              <details v-if="sources(turn.answer).length" class="answer-sources"><summary>{{ text(`${sources(turn.answer).length} 处依据`, `${sources(turn.answer).length} sources`) }}</summary><button v-for="source in sources(turn.answer)" :key="source.kind + source.id" @click="emit('cite', source)"><FileText :size="14" /><span>{{ source.title }}</span><ArrowUpRight :size="13" /></button></details>
              <div v-if="turn.answer.recordId" class="inquiry-feedback"><el-button text size="small" :disabled="turn.feedback" @click="feedback(turn, true)">{{ t('helpful') }}</el-button><el-button text size="small" :disabled="turn.feedback" @click="feedback(turn, false)">{{ t('sendFeedback') }}</el-button></div>
            </template>
          </div>
        </article>
      </div>
    </div>
    <div v-show="visible" class="composer-area">
      <form class="knowledge-composer" @submit.prevent="ask()">
        <el-input ref="input" v-model="question" type="textarea" :autosize="{ minRows: floating ? 1 : 2, maxRows: 6 }" maxlength="4000" resize="none" :disabled="!spaceId" :aria-label="t('query')" :placeholder="text('提出你的问题，例如：这项制度有哪些要求？', 'Ask a question, for example: What does this policy require?')" @keydown="onKey" />
        <div class="composer-toolbar">
          <div class="composer-options">
            <button type="button" :disabled="!spaceId" :title="t('upload')" :aria-label="t('upload')" @click="emit('upload')"><Plus :size="17" /></button>
            <el-popover v-model:visible="scopeOpen" trigger="click" :width="320" placement="top-start" popper-class="knowledge-scope-popover">
              <template #reference><button type="button" class="scope-toggle" :aria-label="t('answerRoute')" :aria-expanded="scopeOpen"><SlidersHorizontal :size="14" /><span>{{ routeText }}</span><ChevronDown :size="12" /></button></template>
              <div class="inquiry-scope-form">
                <fieldset class="scope-modes"><legend>{{ t('answerRoute') }}</legend><label v-for="mode in modes" :key="mode.value" class="scope-mode" :class="{ selected: route === mode.value }"><input v-model="route" type="radio" name="knowledge-answer-mode" :value="mode.value" /><span><strong>{{ t(mode.value) }}</strong><small>{{ mode.description }}</small></span><Check v-if="route === mode.value" :size="16" aria-hidden="true" /></label></fieldset>
                <fieldset v-if="route !== 'fact'" class="scope-versions"><legend>{{ t('versionScope') }}</legend><div class="scope-version-options"><label v-for="option in ['current', 'history', 'all'] as const" :key="option" :class="{ selected: version === option }"><input v-model="version" type="radio" name="knowledge-version-scope" :value="option" /><span>{{ t(option === 'current' ? 'currentVersions' : option === 'history' ? 'historicalVersions' : 'allVersions') }}</span></label></div></fieldset>
              </div>
            </el-popover>
            <span v-if="route !== 'fact'" class="composer-version">{{ versionText }}</span>
          </div>
          <button v-if="loading" type="button" class="send-question" :aria-label="text('停止等待', 'Stop waiting')" @click="stop"><Square :size="15" fill="currentColor" /></button><button v-else type="submit" class="send-question" :disabled="!spaceId || !question.trim()" :aria-label="t('ask')"><ArrowUp :size="18" /></button>
        </div>
      </form>
      <p class="composer-hint">{{ text('回答基于所选知识库与可访问的业务事实，请结合引用核对。', 'Answers use this knowledge space and accessible business facts. Check the cited evidence.') }}</p>
    </div>
  </section>
</template>
<style scoped>
.knowledge-conversation { display: flex; flex: 1; flex-direction: column; min-height: 0; min-width: 0; background: var(--el-bg-color); }
.conversation-heading { display: flex; align-items: center; justify-content: space-between; gap: var(--spacing-md); padding: var(--spacing-lg) var(--spacing-xl); min-height: 28px; flex-shrink: 0; font-size: var(--text-sm); color: var(--el-text-color-secondary); }
.conversation-heading > span, .conversation-heading-actions, .conversation-heading-actions > button { display: flex; gap: var(--spacing-sm); align-items: center; min-width: 0; }
.conversation-heading > span { flex-shrink: 0; }
.conversation-heading-actions { max-width: 60%; }
.conversation-heading-actions > button { border: 0; background: transparent; color: inherit; font: inherit; font-size: var(--text-xs); cursor: pointer; }
.conversation-space > span { white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.conversation-space > svg { flex-shrink: 0; }
.inquiry-fold { flex-shrink: 0; justify-content: center; width: 28px; height: 28px; border-radius: var(--radius-sm); }
.inquiry-fold:hover { background: var(--el-fill-color-light); }
.knowledge-conversation.floating { position: absolute; z-index: 12; inset-inline-end: var(--page-gutter); bottom: var(--spacing-lg); width: 44px; height: 44px; flex: none; background: transparent; }
.knowledge-conversation.floating.expanded { width: min(660px, calc(100% - 2 * var(--page-gutter))); height: auto; max-height: min(640px, calc(100% - var(--spacing-2xl))); border: 1px solid var(--el-border-color); border-radius: var(--radius-lg); background: var(--el-bg-color); box-shadow: var(--elevation-overlay); overflow: hidden; }
.inquiry-launcher { display: grid; place-items: center; position: relative; flex-shrink: 0; width: 44px; height: 44px; padding: 0; border: 1px solid color-mix(in srgb, var(--on-primary) 22%, var(--el-color-primary)); border-radius: var(--radius-full); background: var(--el-color-primary); color: var(--on-primary); box-shadow: 0 0 0 2px color-mix(in srgb, var(--el-bg-color) 88%, transparent), 0 6px 18px color-mix(in srgb, var(--el-color-primary) 34%, rgba(0, 0, 0, .2)); cursor: pointer; transition: background-color var(--transition-fast), transform var(--transition-fast); }
.inquiry-launcher:hover { background: var(--brand-primary-hover); transform: translateY(-1px); }
.launcher-working { position: absolute; top: 2px; right: 2px; width: 7px; height: 7px; border: 2px solid var(--el-bg-color); border-radius: var(--radius-full); background: var(--el-color-success); }
.floating .conversation-heading { padding: var(--spacing-sm) var(--spacing-lg); border-bottom: 1px solid var(--el-border-color-lighter); }
.floating .conversation-scroll { flex: 0 1 auto; padding: var(--spacing-lg); }
.floating .composer-area { padding: var(--spacing-md); }
.floating .composer-hint { margin-bottom: 0; }
.floating .inquiry-question { font-size: var(--text-sm); }
.floating .inquiry-answer { margin-top: var(--spacing-md); }
.conversation-scroll { flex: 1; min-height: 0; overflow-y: auto; overscroll-behavior: contain; padding: var(--spacing-xl); display: flex; flex-direction: column; }
.conversation-welcome { width: 100%; max-width: 720px; margin: auto; padding-block: var(--spacing-2xl); box-sizing: border-box; }
.welcome-mark { color: var(--brand-link, var(--el-color-primary)); margin-bottom: var(--spacing-lg); }
.welcome-eyebrow { font-size: var(--text-xs); color: var(--el-text-color-secondary); letter-spacing: var(--tracking-wide); margin: 0 0 var(--spacing-sm); }
.conversation-welcome h1 { font-size: var(--text-3xl); font-weight: var(--font-semibold); line-height: 1.4; letter-spacing: var(--tracking-display); margin: 0 0 var(--spacing-lg); text-wrap: balance; }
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
.inquiry-answer { margin-top: var(--spacing-xl); }
.answer-byline { display: flex; gap: var(--spacing-sm); align-items: center; font-size: var(--text-sm); margin-bottom: var(--spacing-md); }
.answer-byline svg { color: var(--brand-link, var(--el-color-primary)); }
.answer-byline strong { font-weight: var(--font-medium); }
.answer-byline span { color: var(--el-text-color-secondary); font-size: var(--text-xs); }
.inquiry-sentence { margin-block: var(--spacing-md); font-size: var(--text-reading); }
.inquiry-sentence :deep(.markdown-view) { font-size: var(--text-reading); line-height: var(--leading-reading); }
.inquiry-sentence :deep(p:last-child) { margin-bottom: 0; }
.sentence-citations { display: inline-flex; gap: var(--spacing-xs); flex-wrap: wrap; margin-top: var(--spacing-xs); }
.sentence-citations > button { display: inline-flex; align-items: center; gap: 2px; min-width: 24px; padding: 1px var(--spacing-xs); border: 0; border-radius: var(--radius-xs); background: var(--el-fill-color-light); color: var(--brand-link, var(--el-color-primary)); font: inherit; font-size: var(--text-xs); cursor: pointer; }
.answer-sources { margin-top: var(--spacing-lg); border-block-start: 1px solid var(--el-border-color-lighter); padding-top: var(--spacing-md); font-size: var(--text-xs); color: var(--el-text-color-secondary); }
.answer-sources summary { cursor: pointer; }
.answer-sources > button { display: flex; align-items: center; gap: var(--spacing-sm); width: 100%; padding: var(--spacing-sm) 0; background: none; border: 0; color: var(--el-text-color-regular); font: inherit; text-align: start; cursor: pointer; }
.answer-sources > button > span { flex: 1; min-width: 0; overflow-wrap: anywhere; }
.inquiry-feedback { margin-top: var(--spacing-sm); }
.inquiry-feedback :deep(.el-button) { margin-inline-start: 0; }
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
:global(html:root .el-popover.knowledge-scope-popover) { box-sizing: border-box; max-width: calc(100vw - var(--spacing-xl)); max-height: calc(100dvh - var(--spacing-2xl)); overflow-y: auto; padding: var(--spacing-md); border-radius: var(--radius-md); }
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
.scope-version-options { clear: both; display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: var(--spacing-xs); padding: var(--spacing-xs); background: var(--el-fill-color-light); border-radius: var(--radius-sm); }
.scope-version-options label { position: relative; display: flex; align-items: center; justify-content: center; min-height: 30px; padding-inline: var(--spacing-xs); color: var(--el-text-color-secondary); font-size: var(--text-xs); line-height: var(--leading-base); text-align: center; border-radius: var(--radius-xs); cursor: pointer; }
.scope-version-options label.selected { background: var(--el-bg-color); color: var(--el-text-color-primary); box-shadow: var(--el-box-shadow-lighter); }
.send-question { width: 32px; height: 32px; border-radius: var(--radius-full, 50%); border: 0; display: flex; align-items: center; justify-content: center; background: var(--el-text-color-primary); color: var(--el-bg-color); cursor: pointer; flex-shrink: 0; }
.send-question:disabled { opacity: .3; cursor: not-allowed; }
.composer-hint { margin: var(--spacing-sm) 0 0; text-align: center; font-size: var(--text-xs); color: var(--el-text-color-secondary); line-height: var(--leading-base); }
button:focus-visible, summary:focus-visible { outline: 2px solid var(--el-color-primary); outline-offset: 2px; }
@keyframes inquiry-pulse { 50% { opacity: .35; } }
@media (prefers-reduced-motion: reduce) { .working-dot { animation: none; } .inquiry-launcher { transition: none; } .inquiry-launcher:hover { transform: none; } }
@container (max-width: 900px) { .knowledge-starters { grid-template-columns: 1fr; } .knowledge-starters > button { display: grid; grid-template-columns: 20px 1fr; column-gap: var(--spacing-md); } .knowledge-starters svg { grid-row: span 2; margin: 0; } .conversation-welcome h1 { font-size: var(--text-2xl); } }
@container (max-width: 540px) { .conversation-heading { padding-inline: var(--spacing-lg); } .conversation-scroll { padding: var(--spacing-lg); } .composer-area { padding-inline: var(--spacing-lg); } .composer-version { display: none; } }
</style>

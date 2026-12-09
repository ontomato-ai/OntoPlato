<script setup lang="ts">
import { KnowledgeEmptyState } from "@ontomato/workbench-ui/features/episteme";
import { onBeforeUnmount, ref, watch } from "vue";
import { ElMessage, ElMessageBox } from "element-plus";
import { ArrowUpRight, MessageSquare, Search } from "lucide-vue-next";
import { knowledgeAnswerSchema, type KnowledgeAnswer, type KnowledgeCitation } from "@ontomato/contracts/episteme";
import { useEpistemeText } from "./text";

const props = defineProps<{
  spaceId: string;
  request: (path: string, body?: unknown, signal?: AbortSignal) => Promise<unknown>;
}>();
const emit = defineEmits<{ cite: [citation: KnowledgeCitation] }>();
const t = useEpistemeText();
const question = ref("");
const route = ref<"auto" | "narrative" | "fact" | "mixed">("auto");
const version = ref("current");
const answer = ref<KnowledgeAnswer>();
const submitted = ref("");
const loading = ref(false);
const error = ref("");
let active: AbortController | undefined;

const feedbackSent = ref(false);
async function feedback(helpful: boolean) {
  const activeAnswer = answer.value;
  if (!activeAnswer?.recordId || feedbackSent.value) return;
  const space = props.spaceId;
  let comment = "";
  if (!helpful) {
    try {
      const result = await ElMessageBox.prompt(t("feedbackPrompt"), t("sendFeedback"), {
        inputType: "textarea", confirmButtonText: t("submitFeedback"), cancelButtonText: t("cancel"),
        inputValidator: value => !value?.trim() || value.length > 4000 ? t("feedbackRequired") : true,
      });
      comment = result.value.trim();
    } catch { return; }
  }
  if (answer.value !== activeAnswer || props.spaceId !== space) return;
  feedbackSent.value = true;
  try {
    await props.request("/actions/feedback", { space_id: space, qa_id: activeAnswer.recordId, helpful: String(helpful), comment });
    ElMessage.success(t("feedbackSubmitted"));
  } catch (reason) {
    if (answer.value === activeAnswer) feedbackSent.value = false;
    ElMessage.error(reason instanceof Error ? reason.message : String(reason));
  }
}


function cancel() {
  active?.abort();
  active = undefined;
  loading.value = false;
}
watch(() => props.spaceId, () => {
  cancel();
  answer.value = undefined;
  submitted.value = "";
  error.value = "";
});
onBeforeUnmount(cancel);

async function ask() {
  if (!question.value.trim() || !props.spaceId || loading.value) return;
  const run = new AbortController();
  active = run;
  error.value = "";
  answer.value = undefined;
  submitted.value = question.value.trim();
  feedbackSent.value = false;
  loading.value = true;
  try {
    const result = knowledgeAnswerSchema.parse(await props.request("/answer", {
      space_id: props.spaceId, query: submitted.value, route: route.value, version_scope: version.value,
    }, run.signal));
    if (active === run) answer.value = result;
  } catch (reason) {
    if (active === run) error.value = reason instanceof Error ? reason.message : String(reason);
  } finally {
    if (active === run) cancel();
  }
}
</script>

<template>
  <form class="question-form" @submit.prevent="ask">
    <div class="question-line">
      <el-input v-model="question" clearable maxlength="4000" :aria-label="t('query')" :placeholder="t('askPlaceholder')">
        <template #prefix><Search :size="16" /></template>
      </el-input>
      <el-button type="primary" native-type="submit" :disabled="!spaceId || !question.trim() || loading">{{ t('ask') }}</el-button>
      <el-button v-if="loading" @click="cancel">{{ t('cancel') }}</el-button>
    </div>
    <div class="question-filters">
      <el-select v-model="route" :aria-label="t('answerRoute')">
        <el-option v-for="option in ['auto', 'narrative', 'fact', 'mixed'] as const" :key="option" :value="option" :label="t(option)" />
      </el-select>
      <el-select v-if="route !== 'fact'" v-model="version" :aria-label="t('versionScope')">
        <el-option value="current" :label="t('currentVersions')" />
        <el-option value="history" :label="t('historicalVersions')" />
        <el-option value="all" :label="t('allVersions')" />
      </el-select>
    </div>
  </form>
  <div class="answer-scroll" aria-live="polite" :aria-busy="loading">
    <el-alert v-if="error" :title="error" type="error" show-icon @close="error = ''" />
    <el-skeleton v-else-if="loading" animated :rows="3" />
    <article v-else-if="answer" class="answer-card">
      <h2><MessageSquare :size="17" />{{ submitted }}</h2>
      <el-alert v-if="answer.status !== 'answered'" :title="t(answer.status === 'partial' ? 'partialAnswer' : 'insufficientAnswer')" :type="answer.status === 'partial' ? 'warning' : 'info'" :closable="false" show-icon />
      <div v-for="(sentence, index) in answer.sentences" :key="index" class="answer-sentence">
        <p>{{ sentence.text }}</p>
        <el-button v-for="source in sentence.citations" :key="source.kind + source.id" text type="primary" size="small" @click="emit('cite', source)">
          {{ source.title }}<ArrowUpRight :size="14" />
        </el-button>
      </div>
      <div v-if="answer.recordId" class="answer-feedback">
        <el-button text size="small" :disabled="feedbackSent" @click="feedback(true)">{{ t('helpful') }}</el-button>
        <el-button text size="small" :disabled="feedbackSent" @click="feedback(false)">{{ t('sendFeedback') }}</el-button>
      </div>
    </article>
    <KnowledgeEmptyState v-else :description="t('answerEmpty')" />
  </div>
</template>

<style scoped>
.question-form { display: grid; gap: var(--spacing-md); }
.question-line > .el-button + .el-button { margin-left: 0; }
.question-line, .question-filters { display: flex; align-items: center; gap: var(--spacing-sm); }
.question-line .el-input { max-width: 720px; }
.question-filters .el-select { width: 180px; max-width: 100%; }
.answer-scroll { flex: 1; min-height: 0; overflow: auto; }
.answer-card { max-width: 920px; padding: var(--manager-module-padding, var(--spacing-lg)); border: 1px solid var(--el-border-color); border-radius: var(--radius-md); }
.answer-feedback { margin-top: var(--spacing-md); }
.answer-card h2 { display: flex; align-items: baseline; gap: var(--spacing-sm); margin: 0 0 var(--spacing-md); font-size: var(--text-lg); overflow-wrap: anywhere; }
.answer-card h2 svg { flex-shrink: 0; }
.answer-sentence p { font-size: var(--text-reading); line-height: var(--leading-reading); margin: var(--manager-content-gap, var(--spacing-lg)) 0 var(--spacing-xs); white-space: pre-wrap; overflow-wrap: anywhere; }
.answer-sentence .el-button { max-width: 100%; margin: 0 var(--spacing-xs) var(--spacing-xs) 0; white-space: normal; height: auto; text-align: start; }
@media (max-width: 600px) { .question-line, .question-filters { flex-wrap: wrap; } }
</style>

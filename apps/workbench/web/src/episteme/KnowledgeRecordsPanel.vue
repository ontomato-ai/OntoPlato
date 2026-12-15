<script setup lang="ts">
import { useKnowledgeLabels } from "./knowledge-links";
import KnowledgeDisclosure from "./KnowledgeDisclosure.vue";
import RetrievalSettings from "./RetrievalSettings.vue";
import { knowledgeRetrievalSchema } from "@ontomato/contracts/episteme";
import { KnowledgeEmptyState } from "./knowledge";
import { computed, onBeforeUnmount, ref, watch } from "vue";
import { useRoute } from "vue-router";
import { ElMessage } from "element-plus";
import { confirmDanger, useUnsavedChanges } from "@ontomato/platform-shell";
import { knowledgeCitationSchema, type KnowledgeCitation } from "@ontomato/contracts/episteme";
import ObjectPicker from "./ObjectPicker.vue";
import { useEpistemeText } from "./text";

type Row = Record<string, any>;
type Kind = "qa" | "article" | "evaluation";
const props = defineProps<{ spaceId: string; kind: Kind; request: (path: string, body?: unknown) => Promise<any> }>();
const emit = defineEmits<{ cite: [citation: KnowledgeCitation] }>();
const t = useEpistemeText();
const rows = ref<Row[]>([]), runs = ref<Row[]>([]), documents = ref<Row[]>([]), passages = ref<Row[]>([]);
const regression = ref<{ completed: number; total: number; failures: number }>();
const selected = ref<Row>(), loading = ref(false), saving = ref(false), drawer = ref(false), error = ref("");
const articleClass = ref(""), articleObject = ref(""), editedSentences = ref<string[]>([]), editing = ref(false);
const title = ref(""), question = ref(""), documentId = ref(""), expected = ref<string[]>([]);
const draftBaseline = ref("");
const noAnswer = ref(false);
const evidenceMode = ref<"all" | "any">("all");
const { text } = useKnowledgeLabels();
const draftValue = () => JSON.stringify({ noAnswer: noAnswer.value, evidenceMode: evidenceMode.value, title: title.value, question: question.value, expected: expected.value, edited: editedSentences.value,
  className: articleClass.value, objectId: articleObject.value });
const isDirty = () => drawer.value && !saving.value && draftBaseline.value !== draftValue();
async function closeDrawer() {
  if (saving.value) return false;
  if (isDirty() && !await confirmDanger(t("discardHint"), t("discardTitle"), { confirmButtonText: t("discard"), cancelButtonText: t("cancel") })) return false;
  drawer.value = false;
  return true;
}
const route = useRoute();
useUnsavedChanges({ dirty: isDirty, paths: () => [route.path], guardSamePath: closeDrawer });
defineExpose({ beforeLeave: closeDrawer, refresh });
function beforeClose(done: () => void) { void closeDrawer().then(closed => { if (closed) done(); }); }
const activeKind = computed(() => props.kind === "qa" ? "qaRecords" : props.kind === "article" ? "articles" : "evaluations");

function parse(value: unknown) {
  try { return JSON.parse(String(value ?? "null")); } catch { return null; }
}
function sources(row: Row) {
  return (parse(row.sources_json) ?? []).map((source: Row) => String(source.passage_id));
}
const detail = computed<{ text: string; citations: KnowledgeCitation[] }[]>(() => {
  const row = selected.value;
  if (!row) return [];
  const context = parse(row.context_json);
  return (Array.isArray(context?.sentences) ? context.sentences : []).map((sentence: Row) => ({
    text: String(sentence.text), citations: Array.isArray(sentence.citations)
      ? sentence.citations.map((source: unknown) => knowledgeCitationSchema.safeParse(source)).flatMap((source: any) => source.success ? [source.data] : [])
      : [],
  }));
});
const relevantRuns = computed(() => runs.value.filter(run => run.evaluation_id === selected.value?.id)
  .sort((a, b) => String(b.created_at).localeCompare(String(a.created_at))));
const retrieval = ref(knowledgeRetrievalSchema.parse({}));
const metric = (row: Row, key: string) => { const value = result(row).metrics?.[key]; return typeof value === "number" ? (value * 100).toFixed(1) + "%" : "—"; };
const result = (row: Row) => parse(row.result_json) ?? {};
function configurationLabel(row: Row) {
  const value = parse(row.configuration_json);
  const parser = [...new Set((value?.sources ?? []).map((source: Row) => source.parser))].filter(Boolean).join(", ");
  return [value?.models?.defaultModel, parser].filter(Boolean).join(" · ");
}
let generation = 0;
let mounted = true;
onBeforeUnmount(() => { mounted = false; generation++; });

async function refresh() {
  const current = ++generation;
  const kind = props.kind;
  const suffix = `?space_id=${encodeURIComponent(props.spaceId)}`;
  loading.value = true;
  error.value = "";
  try {
    const [records, history, sources] = await Promise.all([
      props.request(`/records/${kind}${suffix}`),
      kind === "evaluation" ? props.request(`/records/evaluation_run${suffix}`) : [],
      kind === "evaluation" ? props.request(`/documents${suffix}`) : [],
    ]);
    if (current !== generation) return;
    rows.value = records;
    runs.value = history;
    documents.value = sources;
    if (selected.value) selected.value = rows.value.find(row => row.id === selected.value?.id);
  } catch (reason) {
    if (current === generation) error.value = reason instanceof Error ? reason.message : String(reason);
  } finally {
    if (current === generation) loading.value = false;
  }
}

watch(() => [props.spaceId, props.kind], () => {
  drawer.value = false;
  rows.value = [];
  runs.value = [];
  if (props.spaceId) void refresh();
}, { immediate: true });

watch(documentId, async (id, _, onCleanup) => {
  passages.value = [];
  if (!id) return;
  let active = true;
  onCleanup(() => { active = false; });
  try {
    const data = await props.request(`/documents/${encodeURIComponent(id)}`);
    if (active) passages.value = data.passages.filter((item: Row) => item.version_id === data.document.current_version_id &&
      item.parse_revision === data.document.current_parse_revision);
  } catch (reason) { if (active) ElMessage.error(reason instanceof Error ? reason.message : String(reason)); }
});

function show(row?: Row) {
  selected.value = row;
  editing.value = false;
  articleClass.value = ""; articleObject.value = "";
  title.value = row?.title ?? "";
  question.value = row?.question ?? "";
  expected.value = row ? sources(row) : [];
  evidenceMode.value = row && expected.value.length && (parse(row.sources_json) ?? []).every((source: Row) => source.alternative_group === "equivalent") ? "any" : "all";
  noAnswer.value = !!row && !expected.value.length;
  documentId.value = "";
  draftBaseline.value = draftValue();
  drawer.value = true;
  if (row && props.kind === "evaluation" && expected.value.length) {
    const citedDocument = (parse(row.sources_json) ?? [])[0]?.document_id;
    if (citedDocument) documentId.value = citedDocument;
  }
}

async function act(operation: () => Promise<unknown>) {
  if (saving.value) return;
  saving.value = true;
  try { await operation(); await refresh(); ElMessage.success(t("saved")); }
  catch (reason) { ElMessage.error(reason instanceof Error ? reason.message : String(reason)); }
  finally { saving.value = false; }
}

async function save() {
  const common = { space_id: props.spaceId, title: title.value.trim() };
  if (props.kind === "article") {
    const object = articleClass.value && articleObject.value ? { class_name: articleClass.value, object_id: articleObject.value } : undefined;
    await props.request("/articles/generate", { ...common, query: question.value.trim(), object });
  } else {
    await props.request("/actions/save-evaluation", {
      ...common, id: selected.value?.id, question: question.value.trim(), passage_ids: noAnswer.value ? [] : expected.value, evidence_mode: evidenceMode.value,
    });
  }
  drawer.value = false;
}
function editArticle() {
  editedSentences.value = detail.value.map((row: { text: string }) => row.text);
  editing.value = true;
  draftBaseline.value = draftValue();
}
function saveArticle() {
  return act(async () => {
    await props.request(`/articles/${selected.value?.id}/edit`, {
      space_id: props.spaceId, title: title.value.trim(), sentences: editedSentences.value.map(text => text.trim()),
    });
    editing.value = false;
    draftBaseline.value = draftValue();
  });
}
function review(state: string) {
  return act(() => props.request("/actions/review-qa", { space_id: props.spaceId, id: selected.value?.id, state }));
}
function regenerate() {
  return act(async () => {
    const row = selected.value;
    if (!row) return;
    const created = await props.request("/articles/generate", {
      space_id: props.spaceId, title: row.title, query: parse(row.context_json)?.query || row.title,
      object: row.subject_class && row.subject_id ? { class_name: row.subject_class, object_id: row.subject_id } : undefined,
    });
    selected.value = { id: created.id };
  });
}
function evaluate() {
  return act(() => props.request(`/evaluation/${selected.value?.id}/run`, { space_id: props.spaceId, retrieval: retrieval.value }));
}
async function runRegression() {
  if (regression.value || !rows.value.length) return;
  const space = props.spaceId;
  const ids = rows.value.map(row => row.id);
  const progress = { completed: 0, total: ids.length, failures: 0 };
  regression.value = { ...progress };
  try {
    for (const id of ids) {
      if (!mounted || props.spaceId !== space || props.kind !== "evaluation") return;
      try {
        const run = await props.request(`/evaluation/${id}/run`, { space_id: space, retrieval: retrieval.value });
        if (run.state !== "passed") progress.failures++;
      } catch { progress.failures++; }
      progress.completed++;
      regression.value = { ...progress };
    }
    if (!mounted || props.spaceId !== space || props.kind !== "evaluation") return;
    await refresh();
    const message = `${progress.total - progress.failures} / ${progress.total} ${t("passed")}`;
    if (progress.failures) ElMessage.warning(message);
    else ElMessage.success(message);
  } finally { regression.value = undefined; }
}
</script>
<template>
  <section v-loading="loading" class="records episteme-panel">
    <el-alert v-if="error" type="error" :title="error" show-icon @close="error = ''" />
    <div v-if="kind !== 'qa'" class="records-toolbar episteme-panel-toolbar">
      <el-button v-if="kind === 'evaluation'" :loading="!!regression" :disabled="!rows.length || saving" @click="runRegression">
        {{ regression ? `${regression.completed} / ${regression.total}` : t('runRegression') }}
      </el-button>
      <el-button type="primary" :disabled="saving" @click="show()">{{ t(kind === 'article' ? 'generateArticle' : 'newEvaluation') }}</el-button>
    </div>
    <div class="records-table episteme-table-surface">
      <el-table :data="rows" height="100%">
        <el-table-column :label="t(kind === 'qa' ? 'query' : 'recordTitle')" min-width="240">
          <template #default="{ row }"><el-button link type="primary" class="record-link" @click="show(row)">{{ kind === 'qa' ? row.question : row.title }}</el-button></template>
        </el-table-column>
        <el-table-column :label="t('state')" width="180">
          <template #default="{ row }"><el-tag size="small" effect="light" :type="['active', 'confirmed', 'current'].includes(row.state) ? 'success' : row.state === 'stale' ? 'warning' : 'info'">{{ t(({ recorded: 'recorded', current: 'currentVersions', active: 'active', proposed: 'pendingFeedback', unanswered: 'insufficientAnswer', confirmed: 'confirmed', rejected: 'rejected', stale: 'stale' } as const)[row.state as 'current'] ?? 'state') }}</el-tag></template>
        </el-table-column>
        <template #empty><KnowledgeEmptyState :description="t('noRecords')" /></template>
      </el-table>
    </div>
    <el-drawer v-model="drawer" class="episteme-overlay" :title="t(activeKind)" size="min(640px, 100vw)" destroy-on-close :close-on-click-modal="!saving" :close-on-press-escape="!saving" :before-close="beforeClose">
      <template v-if="kind === 'evaluation' || kind === 'article' && !selected">
        <el-form label-position="top" :disabled="saving" @submit.prevent="act(save)">
          <el-form-item :label="t('recordTitle')" required><el-input v-model="title" maxlength="200" /></el-form-item>
          <el-form-item :label="t('query')" required><el-input v-model="question" type="textarea" :rows="3" maxlength="4000" /></el-form-item>
          <ObjectPicker v-if="kind === 'article'" v-model:class-name="articleClass" v-model:object-id="articleObject" @error="error = $event" />
          <template v-if="kind === 'evaluation'">
            <el-checkbox v-model="noAnswer">{{ text('预期没有足够证据', 'Expect insufficient evidence') }}</el-checkbox>
            <KnowledgeDisclosure class="evaluation-retrieval" :title="text('检索配置', 'Retrieval settings')"><RetrievalSettings v-model="retrieval" /></KnowledgeDisclosure>
            <el-form-item v-if="!noAnswer" :label="t('sourceDocument')"><el-select v-model="documentId" filterable clearable><el-option v-for="doc in documents" :key="doc.id" :value="doc.id" :label="doc.title" /></el-select></el-form-item>
            <el-form-item v-if="!noAnswer" :label="t('expectedSources')" required>
              <el-select v-model="expected" multiple filterable collapse-tags collapse-tags-tooltip>
                <el-option v-for="passage in passages" :key="passage.id" :value="passage.id" :label="String(passage.text).slice(0, 100)" />
                <el-option v-for="id in expected.filter(id => !passages.some(row => row.id === id))" :key="id" :value="id" :label="id" />
              </el-select>
            </el-form-item>
            <el-form-item v-if="!noAnswer" :label="text('证据匹配规则', 'Evidence matching')">
              <el-radio-group v-model="evidenceMode">
                <el-radio value="all">{{ text('必须引用全部来源', 'Require every source') }}</el-radio>
                <el-radio value="any">{{ text('任一等价来源即可', 'Accept any equivalent source') }}</el-radio>
              </el-radio-group>
            </el-form-item>
            <p class="evaluation-hint">{{ text('评测检查证据召回和引用，不自动判断答案事实是否正确。等价来源需由维护者确认。', 'Evaluation checks retrieval and citations, not factual correctness. A curator must confirm equivalent sources.') }}</p>
          </template>
        </el-form>
        <el-table v-if="selected && kind === 'evaluation'" :data="relevantRuns" max-height="300">
          <el-table-column :label="t('state')" width="100"><template #default="{ row }"><el-tag size="small" :type="row.state === 'passed' ? 'success' : 'danger'" effect="light">{{ t(row.state === 'passed' ? 'passed' : 'failed') }}</el-tag></template></el-table-column>
          <el-table-column :label="t('citationHits')" width="100"><template #default="{ row }">{{ result(row).hits?.length ?? 0 }} / {{ result(row).expected?.length ?? 0 }}</template></el-table-column>
          <el-table-column :label="text('失败环节', 'Failure stage')" min-width="160"><template #default="{ row }">{{ ({ retrieval: text('未召回预期证据', 'Expected evidence not retrieved'), citation: text('已召回但未引用', 'Retrieved but not cited'), answer: text('回答状态不符', 'Unexpected answer status') } as Record<string, string>)[result(row).failureStage] ?? (row.state === 'passed' ? '—' : text('历史记录未细分', 'Legacy result')) }}</template></el-table-column>
          <el-table-column :label="text('回答状态', 'Answer status')" width="120"><template #default="{ row }">{{ result(row).status === 'answered' ? text('有证据回答', 'Answered') : result(row).status === 'insufficient' ? text('依据不足', 'Insufficient') : '—' }}</template></el-table-column>
          <el-table-column label="Recall@K" width="110"><template #default="{ row }">{{ metric(row, 'recallAtK') }}</template></el-table-column>
          <el-table-column label="nDCG" width="100"><template #default="{ row }">{{ metric(row, 'ndcg') }}</template></el-table-column>
          <el-table-column :label="t('latency')" min-width="110"><template #default="{ row }">{{ result(row).latencyMs }} ms</template></el-table-column>
          <el-table-column :label="t('evaluationConfig')" min-width="180" show-overflow-tooltip><template #default="{ row }">{{ configurationLabel(row) }}</template></el-table-column>
        <template #empty><KnowledgeEmptyState :description="t('noRecords')" /></template></el-table>
      </template>
      <template v-else-if="selected">
        <el-form v-if="editing" label-position="top"><el-form-item :label="t('recordTitle')" required><el-input v-model="title" maxlength="200" /></el-form-item></el-form>
        <h3 v-else>{{ selected.title ?? selected.question }}</h3>
        <el-alert v-if="selected.state === 'stale'" :title="t('stale')" type="warning" :closable="false" show-icon />
        <div v-for="(sentence, index) in detail" :key="index" class="record-sentence">
          <el-input v-if="editing" v-model="editedSentences[index]" type="textarea" maxlength="1600" :rows="2" :aria-label="`${t('edit')} ${index + 1}`" />
          <p v-else>{{ sentence.text }}</p>
          <el-button v-for="source in sentence.citations" :key="source.id" text type="primary" size="small" @click="emit('cite', source)">{{ source.title }}</el-button>
        </div>
        <p v-if="!detail.length">{{ selected.answer ?? selected.text }}</p>
      </template>
      <template #footer>
        <el-button v-if="kind !== 'qa'" :disabled="saving" @click="closeDrawer">{{ t('cancel') }}</el-button>
        <el-button v-if="kind === 'article' && selected && !editing" :loading="saving" @click="regenerate">{{ t('regenerateArticle') }}</el-button>
        <el-button v-if="kind === 'article' && selected?.state === 'current' && detail.length && !editing" type="primary" @click="editArticle">{{ t('edit') }}</el-button>
        <el-button v-if="editing" type="primary" :loading="saving" :disabled="!title.trim() || editedSentences.some(text => !text.trim())" @click="saveArticle">{{ t('save') }}</el-button>
        <template v-if="kind === 'qa' && selected?.state === 'proposed'">
          <el-button :disabled="saving" @click="review('rejected')">{{ t('rejected') }}</el-button>
          <el-button type="primary" :loading="saving" @click="review('confirmed')">{{ t('confirmAnswer') }}</el-button>
        </template>
        <template v-else-if="kind === 'evaluation' || kind === 'article' && !selected">
          <el-button v-if="kind === 'evaluation' && selected" :disabled="saving || !!regression || isDirty()" @click="evaluate">{{ t('runEvaluation') }}</el-button>
          <el-button type="primary" :loading="saving" :disabled="!title.trim() || !question.trim() || kind === 'evaluation' && !noAnswer && !expected.length" @click="act(save)">{{ t(kind === 'article' ? 'generateArticle' : 'save') }}</el-button>
        </template>
      </template>
    </el-drawer>
  </section>
</template>
<style scoped>
.evaluation-retrieval { padding: var(--spacing-sm) 0; margin-bottom: var(--spacing-md); border-bottom: 1px solid var(--el-border-color-lighter); }
.evaluation-hint { color: var(--el-text-color-secondary); font-size: var(--font-size-sm); line-height: var(--leading-base); }
.records { display: flex; flex-direction: column; min-height: 240px; }
.records-toolbar { display: flex; justify-content: flex-end; }
.record-link { max-width: 100%; text-align: start; }
.record-sentence { margin-block: var(--spacing-md); }
.record-sentence p { margin: 0; white-space: pre-wrap; overflow-wrap: anywhere; line-height: var(--leading-base); }
</style>

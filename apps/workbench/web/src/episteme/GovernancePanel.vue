<script setup lang="ts">
import { KnowledgeEmptyState } from "./knowledge";
import { computed, onBeforeUnmount, ref, watch } from "vue";
import type { KnowledgeCitation } from "@ontomato/contracts/episteme";
import KnowledgeEvolution from "./KnowledgeEvolution.vue";
import ClaimAdoption from "./ClaimAdoption.vue";
import KnowledgeProposals from "./KnowledgeProposals.vue";
import KnowledgeRecordsPanel from "./KnowledgeRecordsPanel.vue";
import { useKnowledgeLabels } from "./knowledge-links";
import { useEpistemeText } from "./text";
const props = defineProps<{
  spaceId: string;
  request: (path: string, body?: unknown) => Promise<any>;
}>();
const emit = defineEmits<{ open: [documentId: string, passageId?: string]; cite: [citation: KnowledgeCitation] }>();
const t = useEpistemeText();
const { text } = useKnowledgeLabels();
const coverageFailure = (code?: string) => code === "CLASS_TABLE_NOT_FOUND"
  ? text("对象源表不存在，请管理员检查数据源映射。", "The object source table is missing. Ask an administrator to check its data mapping.")
  : text("无法读取此对象类型，请管理员检查权限与数据源。", "This object type could not be read. Ask an administrator to check permissions and its data source.");
const report = ref<any>(null), feedback = ref<any[]>([]), busy = ref(false), error = ref("");
const tab = ref("health");
const editor = ref<{ beforeLeave: () => Promise<boolean>; refresh: () => Promise<void> }>();
const beforeLeave = async () => await editor.value?.beforeLeave() ?? true;
const extensions = ref({ proposals: false, schema: false, instances: false });
watch(() => props.spaceId, async (id, _, onCleanup) => {
  if (!id) return;
  let active = true;
  onCleanup(() => { active = false; });
  try {
    const flags = await props.request("/extensions");
    if (active && flags) extensions.value = flags;
  } catch { /* Base knowledge governance remains available without either extension. */ }
}, { immediate: true });
const coverage = ref<{ className: string; label: string; covered: number | null; total: number | null; status?: string; reasonCode?: string }[]>([]);
const coverageLoading = ref(false);
watch([tab, () => props.spaceId], async ([current, spaceId], _, onCleanup) => {
  if (current !== "coverage" || !spaceId) return;
  let active = true;
  onCleanup(() => { active = false; coverageLoading.value = false; });
  coverage.value = [];
  coverageLoading.value = true;
  try {
    const data = await props.request(`/object-coverage?space_id=${encodeURIComponent(spaceId)}`);
    if (active) coverage.value = data;
  } catch (reason) {
    if (active) error.value = reason instanceof Error ? reason.message : String(reason);
  } finally { if (active) coverageLoading.value = false; }
});
let generation = 0;
onBeforeUnmount(() => generation++);
async function refresh() {
  const current = ++generation;
  busy.value = true; error.value = "";
  try {
    const [health, notes] = await Promise.all([
      props.request(`/health?space_id=${encodeURIComponent(props.spaceId)}`),
      props.request(`/records/feedback?space_id=${encodeURIComponent(props.spaceId)}`),
    ]);
    if (generation !== current) return;
    report.value = health; feedback.value = notes;
  } catch (reason) { if (generation === current) error.value = reason instanceof Error ? reason.message : String(reason); }
  finally { if (generation === current) busy.value = false; }
}
watch(() => props.spaceId, () => { report.value = null; feedback.value = []; if (props.spaceId) void refresh(); }, { immediate: true });
const cards = computed(() => report.value ? [
  { label: t("documentCoverage"), value: percent(report.value.metrics.coverage) },
  { label: t("freshness"), value: percent(report.value.metrics.freshness) },
  { label: t("adoptionRate"), value: percent(report.value.metrics.adoption) },
  { label: t("unansweredRate"), value: percent(report.value.metrics.unanswered) },
  { label: t("conflicts"), value: report.value.metrics.conflicts },
] : []);
defineExpose({ refresh: async () => { await Promise.all([refresh(), editor.value?.refresh()]); }, beforeLeave });
function percent(value: number | null) { return value === null ? "—" : value > 0 && value < 0.0001 ? "<0.01%" : `${Number((value * 100).toFixed(2))}%`; }
async function review(row: any) {
  busy.value = true; error.value = "";
  try { await props.request("/actions/review-feedback", { id: row.id, space_id: props.spaceId, state: "resolved" }); await refresh(); }
  catch (reason) { error.value = reason instanceof Error ? reason.message : String(reason); }
  finally { busy.value = false; }
}
</script>
<template>
  <section v-loading="busy" class="governance episteme-panel">
    <el-alert v-if="error" :title="error" type="error" show-icon @close="error = ''" />
    <div class="metric-grid"><div v-for="card in cards" :key="card.label" class="metric"><span>{{ card.label }}</span><strong>{{ card.value }}</strong></div></div>
    <p class="metric-hint">{{ t('metricScope') }}</p>
    <div class="governance-toolbar"><el-tabs v-model="tab" :before-leave="beforeLeave"><el-tab-pane :label="t('healthChecks')" name="health" /><el-tab-pane :label="t('knowledgeEvolution')" name="evolution" /><el-tab-pane :label="t('feedbackQueue')" name="feedback" /><el-tab-pane :label="t('knowledgeGaps')" name="gaps" />
      <el-tab-pane :label="t('objectCoverage')" name="coverage" />
      <el-tab-pane :label="t('qaRecords')" name="qa" />
      <el-tab-pane :label="t('articles')" name="article" />
      <el-tab-pane :label="t('evaluations')" name="evaluation" />
      <el-tab-pane v-if="extensions.instances" :label="t('factAdoption')" name="adoption" /><el-tab-pane v-if="extensions.proposals" :label="t('proposals')" name="proposal" /></el-tabs></div>
    <KnowledgeEvolution v-if="tab === 'evolution'" ref="editor" :space-id="spaceId" :request="request" @open="documentId => emit('open', documentId)" />
    <ClaimAdoption v-else-if="tab === 'adoption' && extensions.instances" :space-id="spaceId" :request="request" @open="(documentId, passageId) => emit('open', documentId, passageId)" />
    <KnowledgeProposals v-else-if="tab === 'proposal' && extensions.proposals" ref="editor" :space-id="spaceId" :capabilities="extensions" :request="request" @open="(documentId, passageId) => emit('open', documentId, passageId)" />
    <KnowledgeRecordsPanel v-else-if="tab === 'qa' || tab === 'article' || tab === 'evaluation'" ref="editor" :space-id="spaceId" :kind="tab" :request="request" @cite="emit('cite', $event)" />
    <div v-else class="governance-table episteme-table-surface">
      <el-table v-if="tab === 'health'" :data="report?.issues ?? []" height="100%">
        <el-table-column :label="t('issueKind')" width="190"><template #default="{row}"><el-tag size="small" effect="light" :type="row.kind === 'conflict' ? 'danger' : 'warning'">{{ t(row.kind) }}</el-tag></template></el-table-column>
        <el-table-column :label="t('title')" min-width="220"><template #default="{row}"><el-button link type="primary" @click="emit('open', row.documentId)">{{ row.title }}</el-button></template></el-table-column>
        <template #empty><KnowledgeEmptyState :description="t('noHealthIssues')" /></template>
      </el-table>
      <el-table v-else-if="tab === 'feedback'" :data="feedback" height="100%">
        <el-table-column :label="t('feedbackComment')" prop="comment" min-width="220" />
        <el-table-column :label="t('query')" prop="query" min-width="180" />
        <el-table-column :label="t('state')" width="180"><template #default="{row}"><el-tag size="small" effect="light" :type="row.state === 'resolved' ? 'success' : 'info'">{{ t(row.state === 'resolved' ? 'resolved' : 'pendingFeedback') }}</el-tag></template></el-table-column>
        <el-table-column width="160"><template #default="{row}"><el-button v-if="row.state !== 'resolved'" link type="primary" :disabled="busy" @click="review(row)">{{ t('resolveFeedback') }}</el-button></template></el-table-column>
        <template #empty><KnowledgeEmptyState :description="t('noFeedback')" /></template>
      </el-table>
      <el-table v-else-if="tab === 'coverage'" v-loading="coverageLoading" :data="coverage" height="100%">
        <el-table-column :label="t('className')" prop="label" min-width="220" />
        <el-table-column :label="t('objectCoverage')" min-width="150"><template #default="{row}"><span v-if="row.status && row.status !== 'ok'" role="status">{{ coverageFailure(row.reasonCode) }}</span><span v-else>{{ percent(row.total ? row.covered / row.total : null) }} · {{ row.covered }} / {{ row.total }}</span></template></el-table-column>
      <template #empty><KnowledgeEmptyState :description="t('noRecords')" /></template></el-table>
      <el-table v-else :data="report?.gaps ?? []" height="100%"><el-table-column prop="question" :label="t('query')" min-width="240" /><el-table-column prop="count" :label="t('occurrences')" width="100" /><template #empty><KnowledgeEmptyState :description="t('noGaps')" /></template></el-table>
    </div>
  </section>
</template>
<style scoped>
.governance { overflow: auto; }
.governance > :not(.governance-table, .episteme-panel) { flex-shrink: 0; }
.governance-table { min-height: 240px; flex-shrink: 0; }
.metric-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(min(100%, 110px), 1fr)); gap: 1px; overflow: hidden; border: 1px solid var(--el-border-color); border-radius: var(--radius-md); background: var(--el-border-color-lighter); }
.metric { display: grid; grid-template-rows: 1fr auto; gap: var(--spacing-sm); padding: var(--spacing-lg); background: var(--el-bg-color); }
.metric span, .metric-hint { color: var(--el-text-color-secondary); font-size: var(--text-sm); }
.metric span { line-height: var(--leading-sm); }
.metric strong { font-variant-numeric: tabular-nums; font-size: var(--text-title); font-weight: var(--font-semibold); }
.metric-hint { margin: 0; line-height: var(--leading-base); }
.governance-toolbar { display: flex; align-items: center; gap: var(--manager-content-gap, var(--spacing-lg)); }
.governance-toolbar .el-tabs { flex: 1; min-width: 0; }
.governance-toolbar :deep(.el-tabs__header) { margin: 0; }
</style>

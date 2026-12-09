<script setup lang="ts">
import { KnowledgeEmptyState } from "@ontomato/workbench-ui/features/episteme";
import { computed, ref, watch } from "vue";
import { ElMessage } from "element-plus";
import { useRoute } from "vue-router";
import { confirmDanger, useUnsavedChanges } from "@ontomato/platform-shell";
import { useEpistemeText } from "./text";

type Row = Record<string, any>;
const props = defineProps<{
  spaceId: string;
  capabilities: { proposals: boolean; schema: boolean; instances: boolean };
  request: (path: string, body?: unknown) => Promise<any>;
}>();
const emit = defineEmits<{ open: [documentId: string, passageId?: string] }>();
const t = useEpistemeText();
const classes = ref<Row[]>([]), documents = ref<Row[]>([]), candidateClass = ref(""), candidateDocument = ref("");
const selectedDocuments = ref<string[]>([]);
const rows = ref<Row[]>([]), suggestions = ref<Row[]>([]), selected = ref<Row>();
const drawer = ref(false), loading = ref(false), working = ref(false), error = ref("");
const kind = ref<"schema" | "instance" | "bootstrap" | "primitive">("schema"), query = ref(""), checked = ref(false);
const localizedKinds = { instance: "newInstance", type: "objectType", property: "attribute", relationship: "proposalRelationship", definition: "primitiveDefinition", metric: "primitiveMetric", workflow: "primitiveWorkflow", skill: "primitiveSkill" } as const;
const parse = (value: unknown) => { try { return JSON.parse(String(value ?? "null")); } catch { return null; } };
const details = computed<Row>(() => parse(selected.value?.details_json) ?? {});
const sources = computed<Row[]>(() => parse(selected.value?.sources_json) ?? []);
let generation = 0;
const baseline = ref("");
const draft = () => JSON.stringify([kind.value, query.value, candidateClass.value, candidateDocument.value, selectedDocuments.value, checked.value]);
const isDirty = () => drawer.value && baseline.value !== draft();
async function closeDrawer() {
  if (working.value) return false;
  if (isDirty() && !await confirmDanger(t("discardHint"), t("discardTitle"), { confirmButtonText: t("discard"), cancelButtonText: t("cancel") })) return false;
  drawer.value = false;
  return true;
}
const route = useRoute();
useUnsavedChanges({ dirty: isDirty, paths: () => [route.path], guardSamePath: closeDrawer });
defineExpose({ beforeLeave: closeDrawer, refresh });
function beforeClose(done: () => void) { void closeDrawer().then(closed => { if (closed) done(); }); }

async function refresh() {
  const current = ++generation;
  if (!props.spaceId) return;
  loading.value = true; error.value = "";
  try {
    const result: Row[] = await props.request(`/records/proposal?space_id=${encodeURIComponent(props.spaceId)}`);
    if (generation !== current) return;
    rows.value = result;
    if (selected.value) selected.value = result.find(row => row.id === selected.value?.id);
  } catch (reason) {
    if (generation === current) error.value = reason instanceof Error ? reason.message : String(reason);
  } finally { if (generation === current) loading.value = false; }
}

watch(() => props.spaceId, () => { drawer.value = false; rows.value = []; void refresh(); }, { immediate: true });

async function show(row?: Row) {
  selected.value = row; suggestions.value = []; checked.value = false; query.value = "";
  kind.value = props.capabilities.schema ? "schema" : "instance";
  drawer.value = true;
  candidateClass.value = ""; candidateDocument.value = ""; selectedDocuments.value = [];
  baseline.value = draft();
  if (!row && (props.capabilities.instances || props.capabilities.schema)) {
    try {
      [classes.value, documents.value] = await Promise.all([
        props.request("/object-types"),
        props.request(`/documents?space_id=${encodeURIComponent(props.spaceId)}`),
      ]);
    } catch (reason) { ElMessage.error(reason instanceof Error ? reason.message : String(reason)); }
  }
  if (row?.kind !== "instance") return;
  const current = row.id;
  try {
    const data = await props.request("/object-options", { class_name: details.value.class_name, query: details.value.label || details.value.object_id, limit: 12 });
    if (selected.value?.id === current) suggestions.value = data.items;
  } catch (reason) {
    if (selected.value?.id === current) ElMessage.error(reason instanceof Error ? reason.message : String(reason));
  }
}

async function act(operation: () => Promise<void>) {
  if (working.value) return;
  working.value = true;
  try { await operation(); await refresh(); }
  catch (reason) { ElMessage.error(reason instanceof Error ? reason.message : String(reason)); }
  finally { working.value = false; }
}
function generate() {
  return act(async () => {
    const result = await props.request("/proposals/generate", { space_id: props.spaceId, kind: kind.value, query: query.value.trim(), document_ids: kind.value === "bootstrap" ? selectedDocuments.value : undefined, class_name: kind.value === "instance" && candidateClass.value || undefined, document_id: kind.value === "instance" && candidateDocument.value || undefined });
    if (result.length) drawer.value = false;
    else ElMessage.info(t("noProposalsGenerated"));
  });
}
function backfill() {
  return act(async () => {
    const record = selected.value;
    if (!record) return;
    const result = await props.request("/proposals/generate", {
      space_id: props.spaceId, kind: "instance", backfill_id: record.id, query: record.title,
    });
    if (!result.length) ElMessage.info(t("noProposalsGenerated"));
    else { ElMessage.success(t("saved")); drawer.value = false; }
  });
}
function exportDraft() {
  return act(async () => {
    const record = selected.value;
    if (!record) return;
    const handoff = await props.request(`/proposals/${encodeURIComponent(record.id)}/handoff?space_id=${encodeURIComponent(props.spaceId)}`);
    const url = URL.createObjectURL(new Blob([JSON.stringify(handoff, null, 2)], { type: "application/json" }));
    const link = document.createElement("a");
    link.href = url; link.download = `${record.kind}-${record.id}.json`;
    link.click(); URL.revokeObjectURL(url);
  });
}
function change(operation: string, state?: string) {
  return act(async () => {
    const payload = { id: selected.value?.id, space_id: props.spaceId, state, identity_reviewed: checked.value };
    if (operation === "review-proposal") await props.request(`/actions/${operation}`, payload);
    else {
      await props.request("/approvals", { id: selected.value?.id, space_id: props.spaceId, operation });
      ElMessage.info(t("approvalSubmitted"));
      drawer.value = false;
    }
    ElMessage.success(t("saved"));
  });
}
</script>
<template>
    <section v-loading="loading" class="proposals episteme-panel">
    <el-alert v-if="error" :title="error" show-icon type="error" @close="error = ''" />
    <div class="proposal-toolbar episteme-panel-toolbar"><el-button type="primary" @click="show()">{{ t('generateProposals') }}</el-button></div>
    <div class="proposal-table episteme-table-surface">
      <el-table :data="rows" height="100%">
        <el-table-column :label="t('recordTitle')" min-width="220"><template #default="{ row }"><el-button link type="primary" @click="show(row)">{{ row.title }}</el-button></template></el-table-column>
        <el-table-column :label="t('proposalKind')" width="150"><template #default="{ row }">{{ t(localizedKinds[row.kind as keyof typeof localizedKinds]) }}</template></el-table-column>
        <el-table-column :label="t('state')" width="160"><template #default="{ row }"><el-tag size="small" effect="light" :type="row.state === 'applied' ? 'success' : row.state === 'stale' ? 'warning' : 'info'">{{ t(({ applied: 'proposalApplied', proposed: 'pendingFeedback', confirmed: 'confirmed', rejected: 'rejected', stale: 'stale' } as const)[row.state as 'applied'] ?? 'state') }}</el-tag></template></el-table-column>
        <template #empty><KnowledgeEmptyState :description="t('noRecords')" /></template>
      </el-table>
    </div>
    <el-drawer v-model="drawer" class="episteme-overlay" :title="t(selected ? 'proposals' : 'generateProposals')" size="min(620px, 100vw)" destroy-on-close :close-on-click-modal="!working" :close-on-press-escape="!working" :before-close="beforeClose">
      <el-form v-if="!selected" label-position="top" :disabled="working" @submit.prevent="generate">
        <el-form-item :label="t('proposalKind')">
          <el-select v-model="kind">
            <el-option v-if="capabilities.schema" value="schema" :label="t('schemaProposal')" />
            <el-option v-if="capabilities.schema" value="bootstrap" :label="t('bootstrapProposal')" />
            <el-option v-if="capabilities.schema" value="primitive" :label="t('primitiveProposal')" />
            <el-option v-if="capabilities.instances" value="instance" :label="t('newInstance')" />
          </el-select>
        </el-form-item>
        <el-form-item v-if="kind === 'bootstrap'" :label="t('bootstrapDocuments')" required><el-select v-model="selectedDocuments" multiple filterable><el-option v-for="item in documents.filter(document => document.state === 'active')" :key="item.id" :value="item.id" :label="item.title" /></el-select></el-form-item>
        <template v-if="kind === 'instance'">
          <el-form-item :label="t('className')"><el-select v-model="candidateClass" filterable clearable><el-option v-for="item in classes" :key="item.name" :value="item.name" :label="item.label || item.name" /></el-select></el-form-item>
          <el-form-item :label="t('sourceDocument')"><el-select v-model="candidateDocument" filterable clearable><el-option v-for="item in documents.filter(document => document.state === 'active')" :key="item.id" :value="item.id" :label="item.title" /></el-select></el-form-item>
        </template>
        <el-form-item :label="t('proposalScope')" required><el-input v-model="query" type="textarea" :rows="3" maxlength="4000" /></el-form-item>
      </el-form>
      <template v-else>
        <h3>{{ selected.title }}</h3>
        <el-descriptions :column="1" border>
          <el-descriptions-item v-if="details.class_name" :label="t('className')">{{ details.class_name }}</el-descriptions-item>
          <el-descriptions-item :label="t(selected.kind === 'instance' ? 'objectId' : 'recordTitle')">{{ details.object_id ?? details.name }}</el-descriptions-item>
          <el-descriptions-item v-if="details.content" :label="t('primitiveDraft')"><pre class="draft-content">{{ details.content }}</pre></el-descriptions-item>
          <el-descriptions-item v-if="details.description" :label="t('proposalDescription')">{{ details.description }}</el-descriptions-item>
          <el-descriptions-item v-if="details.closest_existing" :label="t('closestModel')">{{ details.closest_existing }}</el-descriptions-item>
          <el-descriptions-item v-if="details.reuse_reason" :label="t('reuseReason')">{{ details.reuse_reason }}</el-descriptions-item>
        </el-descriptions>
        <el-alert v-if="['definition', 'metric', 'workflow', 'skill'].includes(selected.kind)" :title="t('primitivePending')" type="info" :closable="false" />
        <h4>{{ t('citedPassages') }}</h4>
        <div v-for="(source, index) in sources" :key="source.passage_id"><el-button text type="primary" @click="emit('open', source.document_id, source.passage_id)">{{ t('sourceDocument') }} {{ index + 1 }}</el-button></div>
        <template v-if="selected.kind === 'instance'">
          <h4>{{ t('similarObjects') }}</h4>
          <el-table :data="suggestions" max-height="200"><el-table-column prop="label" :label="t('recordTitle')" /><el-table-column prop="id" :label="t('objectId')" /><template #empty><KnowledgeEmptyState :description="t('noRecords')" /></template></el-table>
          <el-checkbox v-if="selected.state === 'proposed'" v-model="checked">{{ t('identityChecked') }}</el-checkbox>
        </template>
      </template>
      <template #footer>
        <el-button :disabled="working" @click="closeDrawer">{{ t('cancel') }}</el-button>
        <el-button v-if="!selected" type="primary" :loading="working" :disabled="!query.trim() || kind === 'bootstrap' && selectedDocuments.length < 2" @click="generate">{{ t('generateProposals') }}</el-button>
        <template v-else-if="selected.state === 'proposed'">
          <el-button :disabled="working" @click="change('review-proposal', 'rejected')">{{ t('rejected') }}</el-button>
          <el-button type="primary" :loading="working" :disabled="selected.kind === 'instance' && !checked" @click="change('review-proposal', 'confirmed')">{{ t('confirm') }}</el-button>
        </template>
        <el-button v-else-if="selected.state === 'confirmed' && ['definition', 'metric', 'workflow', 'skill'].includes(selected.kind)" type="primary" :loading="working" @click="exportDraft">{{ t('exportPrimitive') }}</el-button>
        <el-button v-else-if="selected.state === 'applied' && selected.kind === 'type' && capabilities.instances" type="primary" :loading="working" @click="backfill">{{ t('backfillInstances') }}</el-button>
        <el-button v-else-if="selected.state === 'confirmed' && !['definition', 'metric', 'workflow', 'skill'].includes(selected.kind)" type="primary" :loading="working" @click="change(selected.kind === 'instance' ? 'adopt-proposal' : 'apply-schema-proposal')">
          {{ t(selected.kind === 'instance' ? 'adoptProposal' : ['definition', 'metric', 'workflow', 'skill'].includes(selected.kind) ? 'approvePrimitive' : 'applySchema') }}
        </el-button>
      </template>
    </el-drawer>
  </section>
</template>
<style scoped>
.proposals { display: flex; flex-direction: column; min-height: 240px; }
.draft-content { white-space: pre-wrap; overflow-wrap: anywhere; font: inherit; margin: 0; }
.proposal-toolbar { display: flex; justify-content: flex-end; }
</style>

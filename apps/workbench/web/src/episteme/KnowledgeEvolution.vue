<script setup lang="ts">
import { KnowledgeEmptyState } from "@ontomato/workbench-ui/features/episteme";
import { ref, watch } from "vue";
import { ElMessage } from "element-plus";
import ObjectPicker from "./ObjectPicker.vue";
import { useEpistemeText } from "./text";

type Row = Record<string, any>;
const props = defineProps<{ spaceId: string; request: (path: string, body?: unknown) => Promise<any> }>();
const emit = defineEmits<{ open: [documentId: string] }>();
const t = useEpistemeText();
const tab = ref("changes"), loading = ref(false), error = ref(""), sources = ref<Row[]>([]), connectors = ref<Row[]>([]), plans = ref<Row[]>([]), subscriptions = ref<Row[]>([]), notifications = ref<Row[]>([]), definitions = ref<Row[]>([]);
const sourceTitle = ref(""), connectorId = ref(""), title = ref(""), scope = ref("space"), className = ref(""), objectId = ref(""), definitionId = ref(""), parameters = ref("{}");
const labels = { active: "evolutionActive", paused: "evolutionPaused", synced: "evolutionSynced", unchanged: "evolutionUnchanged", failed: "evolutionFailed", publish: "evolutionPublish", offline: "evolutionOffline", reextract: "reextraction", baseline: "evolutionBaseline", model_changed: "evolutionModelChanged", index_pending: "evolutionIndexPending" } as const;
const displayState = (value: string) => t(labels[value as keyof typeof labels] ?? "state");
const displayTime = (value: string) => {
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? value : new Intl.DateTimeFormat(undefined, { dateStyle: "medium", timeStyle: "short" }).format(date);
};
const results = ref<Row[]>([]);
const sourceDraft = () => JSON.stringify([sourceTitle.value, connectorId.value]);
const subscriptionDraft = () => JSON.stringify([title.value, scope.value, className.value, objectId.value, definitionId.value, parameters.value]);
const sourceBaseline = ref(sourceDraft()), subscriptionBaseline = ref(subscriptionDraft());
const dirty = () => sourceBaseline.value !== sourceDraft() || subscriptionBaseline.value !== subscriptionDraft();
import { confirmDanger } from "@ontomato/platform-shell";
async function beforeLeave() {
  if (loading.value) return false;
  if (dirty() && !await confirmDanger(t("discardHint"), t("discardTitle"), { confirmButtonText: t("discard"), cancelButtonText: t("cancel") })) return false;
  return true;
}
let generation = 0;
async function refresh() {
  const current = ++generation;
  if (!props.spaceId) return;
  loading.value = true; error.value = "";
  try {
    const space = encodeURIComponent(props.spaceId);
    const loaded = await Promise.allSettled([
      props.request(`/records/source?space_id=${space}`), props.request("/connectors"), props.request(`/reextraction-plan?space_id=${space}`),
      props.request(`/records/subscription?space_id=${space}`), props.request(`/notifications?space_id=${space}`), props.request("/definition-options"),
    ]);
    if (current !== generation) return;
    const values = loaded.map(result => result.status === "fulfilled" ? result.value : []);
    [sources.value, connectors.value, plans.value, subscriptions.value, notifications.value, definitions.value] = values;
    const failures = loaded.filter(result => result.status === "rejected");
    if (failures.length) error.value = t("evolutionLoadFailed");
  } catch (reason) { if (current === generation) error.value = reason instanceof Error ? reason.message : String(reason); }
  finally { if (current === generation) loading.value = false; }
}
watch(() => props.spaceId, () => { results.value = []; sourceTitle.value = ""; title.value = ""; connectorId.value = ""; scope.value = "space"; className.value = ""; objectId.value = ""; definitionId.value = ""; parameters.value = "{}"; sourceBaseline.value = sourceDraft(); subscriptionBaseline.value = subscriptionDraft(); void refresh(); }, { immediate: true });
async function act(fn: () => Promise<void>) {
  if (loading.value) return;
  loading.value = true;
  try { await fn(); await refresh(); }
  catch (reason) { error.value = reason instanceof Error ? reason.message : String(reason); }
  finally { loading.value = false; }
}
function saveSource() { return act(async () => { await props.request("/actions/save-source", { space_id: props.spaceId, title: sourceTitle.value.trim(), connector_id: connectorId.value }); sourceTitle.value = ""; connectorId.value = ""; sourceBaseline.value = sourceDraft(); }); }
function sync(row: Row) { return act(async () => { results.value = await props.request(`/sources/${encodeURIComponent(row.id)}/sync`, {}); }); }
function saveSubscription() { return act(async () => {
  let selected: Row = { kind: scope.value };
  if (scope.value === "object") selected = { ...selected, class_name: className.value, object_id: objectId.value };
  if (scope.value === "definition") selected = { ...selected, definition_id: definitionId.value, parameters: JSON.parse(parameters.value) };
  await props.request("/actions/save-subscription", { space_id: props.spaceId, title: title.value.trim(), scope: selected }); title.value = ""; subscriptionBaseline.value = subscriptionDraft();
}); }
function pause(row: Row) { return act(async () => { await props.request(`/actions/save-${tab.value === 'sources' ? 'source' : 'subscription'}`, {
  id: row.id, space_id: props.spaceId, title: row.title, connector_id: row.connector_id, scope: row.scope_json ? JSON.parse(row.scope_json) : undefined,
  state: row.state === "active" ? "paused" : "active",
}); }); }
function ack(row: Row) { return act(async () => { await props.request("/actions/ack-change", { space_id: props.spaceId, subscription_id: row.subscription_id, change_id: row.change_id }); }); }
function reextract(row: Row) { return act(async () => { await props.request("/reextract", { space_id: props.spaceId, document_id: row.document_id, model_hash: row.model_hash }); ElMessage.success(t("saved")); }); }
defineExpose({ refresh, beforeLeave });
</script>
<template>
  <section v-loading="loading" class="evolution episteme-panel">
    <el-alert v-if="error" :title="error" type="error" show-icon @close="error = ''" />
    <el-tabs v-model="tab"><el-tab-pane :label="t('notifications')" name="changes" /><el-tab-pane :label="t('subscriptions')" name="subscriptions" /><el-tab-pane :label="t('syncSources')" name="sources" /><el-tab-pane :label="t('reextraction')" name="reextract" /></el-tabs>
    <template v-if="tab === 'changes'">
      <div class="episteme-table-surface"><el-table height="100%" :data="notifications"><el-table-column min-width="220" show-overflow-tooltip prop="subscription_title" :label="t('subscriptions')" /><el-table-column :label="t('changeKind')" min-width="160"><template #default="{ row }">{{ displayState(row.kind) }}</template></el-table-column><el-table-column min-width="190" show-overflow-tooltip :label="t('changeTime')"><template #default="{ row }">{{ displayTime(row.created_at) }}</template></el-table-column><el-table-column min-width="240"><template #default="{ row }"><el-button link type="primary" @click="emit('open', row.document_id)">{{ t('sourceDocument') }}</el-button><el-button v-if="!row.read" link @click="ack(row)">{{ t('markRead') }}</el-button><span v-else>{{ t('alreadyRead') }}</span></template></el-table-column><template #empty><KnowledgeEmptyState :description="t('noRecords')" /></template></el-table></div>
    </template>
    <template v-else-if="tab === 'sources'">
      <el-form label-position="top" class="evolution-form" @submit.prevent="saveSource"><el-form-item :label="t('recordTitle')"><el-input v-model="sourceTitle" /></el-form-item><el-form-item :label="t('connector')"><el-select v-model="connectorId"><el-option v-for="item in connectors" :key="item.id" :value="item.id" :label="`${item.id} · ${item.kind}`" /></el-select></el-form-item><el-button type="primary" :disabled="!sourceTitle.trim() || !connectorId" @click="saveSource">{{ t('addSource') }}</el-button></el-form>
      <div class="episteme-table-surface"><el-table height="100%" :data="sources"><el-table-column min-width="220" show-overflow-tooltip prop="title" :label="t('recordTitle')" /><el-table-column min-width="180" show-overflow-tooltip prop="connector_id" :label="t('connector')" /><el-table-column :label="t('state')" width="180"><template #default="{ row }"><el-tag size="small" effect="light" :type="row.state === 'failed' ? 'danger' : ['active', 'synced'].includes(row.state) ? 'success' : 'info'">{{ displayState(row.state) }}</el-tag></template></el-table-column><el-table-column min-width="240"><template #default="{ row }"><el-button v-if="row.state === 'active'" link type="primary" @click="sync(row)">{{ t('syncNow') }}</el-button><el-button link @click="pause(row)">{{ t(row.state === 'active' ? 'pauseSource' : 'resumeSource') }}</el-button></template></el-table-column><template #empty><KnowledgeEmptyState :description="t('noRecords')" /></template></el-table></div>
      <div v-if="results.length" class="episteme-table-surface"><el-table height="100%" :data="results"><el-table-column min-width="180" show-overflow-tooltip prop="external_id" :label="t('sourceItem')" /><el-table-column :label="t('state')" width="180"><template #default="{ row }"><el-tag size="small" effect="light" :type="row.state === 'failed' ? 'danger' : ['active', 'synced'].includes(row.state) ? 'success' : 'info'">{{ displayState(row.state) }}</el-tag></template></el-table-column><el-table-column prop="error" :label="t('syncError')" /><template #empty><KnowledgeEmptyState :description="t('noRecords')" /></template></el-table></div>
    </template>
    <template v-else-if="tab === 'subscriptions'">
      <el-form label-position="top" class="evolution-form" @submit.prevent="saveSubscription"><el-form-item :label="t('recordTitle')"><el-input v-model="title" /></el-form-item><el-form-item :label="t('subscriptionScope')"><el-select v-model="scope"><el-option value="space" :label="t('space')" /><el-option value="object" :label="t('linkedObject')" /><el-option value="definition" :label="t('definition')" /></el-select></el-form-item><ObjectPicker v-if="scope === 'object'" v-model:class-name="className" v-model:object-id="objectId" @error="error = $event" /><template v-if="scope === 'definition'"><el-form-item :label="t('definition')"><el-select v-model="definitionId"><el-option v-for="item in definitions" :key="item.id" :value="item.id" :label="item.name" /></el-select></el-form-item><el-form-item :label="t('definitionParameters')"><el-input v-model="parameters" type="textarea" /></el-form-item></template><el-button type="primary" :disabled="!title.trim() || scope === 'object' && (!className || !objectId) || scope === 'definition' && !definitionId" @click="saveSubscription">{{ t('addSubscription') }}</el-button></el-form>
      <div class="episteme-table-surface"><el-table height="100%" :data="subscriptions"><el-table-column min-width="220" show-overflow-tooltip prop="title" :label="t('recordTitle')" /><el-table-column :label="t('state')" width="180"><template #default="{ row }"><el-tag size="small" effect="light" :type="row.state === 'failed' ? 'danger' : ['active', 'synced'].includes(row.state) ? 'success' : 'info'">{{ displayState(row.state) }}</el-tag></template></el-table-column><el-table-column min-width="240"><template #default="{ row }"><el-button link @click="pause(row)">{{ t(row.state === 'active' ? 'pauseSource' : 'resumeSource') }}</el-button></template></el-table-column><template #empty><KnowledgeEmptyState :description="t('noRecords')" /></template></el-table></div>
    </template>
    <template v-else><p class="evolution-hint">{{ t('reextractHint') }}</p><div class="episteme-table-surface"><el-table height="100%" :data="plans"><el-table-column min-width="220" show-overflow-tooltip prop="title" :label="t('sourceDocument')" /><el-table-column :label="t('changeKind')" min-width="160"><template #default="{ row }">{{ displayState(row.reason) }}</template></el-table-column><el-table-column min-width="240"><template #default="{ row }"><el-button link type="primary" @click="reextract(row)">{{ t('reextractNow') }}</el-button></template></el-table-column><template #empty><KnowledgeEmptyState :description="t('noRecords')" /></template></el-table></div></template>
  </section>
</template>
<style scoped>
.evolution { overflow: auto; }
.evolution > .el-tabs { flex-shrink: 0; }
.evolution :deep(.el-tabs__header) { margin: 0; }
.evolution > .episteme-table-surface { min-height: 240px; flex-shrink: 0; }
.evolution-form { display: flex; align-items: flex-end; flex-wrap: wrap; gap: var(--manager-module-gap, var(--spacing-lg)) var(--manager-control-gap, var(--spacing-sm)); flex-shrink: 0; }
.evolution-form :deep(.el-form-item) { flex: 1 1 200px; min-width: 0; max-width: 320px; margin: 0; }
.evolution-form :deep(.el-select) { width: 100%; min-width: 0; }
.evolution-hint { margin: 0; color: var(--el-text-color-secondary); font-size: var(--text-sm); line-height: var(--leading-base); }
@container (max-width: 600px) { .evolution-form :deep(.el-form-item) { flex-basis: 100%; max-width: none; } }
</style>

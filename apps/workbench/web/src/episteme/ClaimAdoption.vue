<script setup lang="ts">
import { KnowledgeEmptyState } from "@ontomato/workbench-ui/features/episteme";
import { computed, ref, watch } from "vue";
import { ElMessage } from "element-plus";
import { useEpistemeText } from "./text";
type Row = Record<string, any>;
const props = defineProps<{ spaceId: string; request: (path: string, body?: unknown) => Promise<any> }>();
const emit = defineEmits<{ open: [documentId: string, passageId?: string] }>();
const t = useEpistemeText();
const stateLabel = (state: string) => t(({ confirmed: "confirmed", applied: "proposalApplied", proposed: "pendingFeedback", conflict: "conflict", rejected: "rejected" } as const)[state as "confirmed"] ?? "needs_recheck");
const rows = ref<Row[]>([]), selected = ref<Row>(), facts = ref<Row[]>([]);
const drawer = ref(false), loading = ref(false), working = ref(false), detailLoading = ref(false), error = ref("");
const relationshipValue = ref(false);
const current = computed(() => selected.value?.object_id ? relationshipValue.value : facts.value.find(row => row.name === selected.value?.predicate)?.value ?? null);
const parse = (value: string) => { try { return JSON.parse(value); } catch { return value; } };
const display = (value: unknown) => value === null || value === undefined ? "—" : typeof value === "object" ? JSON.stringify(value) : String(value);
let generation = 0;

async function refresh() {
  const run = ++generation;
  loading.value = true; error.value = "";
  try {
    const data = await props.request(`/claims?space_id=${encodeURIComponent(props.spaceId)}`);
    if (run === generation) rows.value = data;
  } catch (reason) { if (run === generation) error.value = reason instanceof Error ? reason.message : String(reason); }
  finally { if (run === generation) loading.value = false; }
}
watch(() => props.spaceId, () => { rows.value = []; drawer.value = false; if (props.spaceId) void refresh(); }, { immediate: true });

async function show(row: Row) {
  selected.value = row; facts.value = []; drawer.value = true; detailLoading.value = true; error.value = "";
  try {
    const data = await props.request("/claim-current", { id: row.id });
    if (selected.value?.id === row.id) { facts.value = data.properties ?? []; relationshipValue.value = data.relationship ?? false; }
  } catch (reason) {
    if (selected.value?.id === row.id) error.value = reason instanceof Error ? reason.message : String(reason);
  } finally { if (selected.value?.id === row.id) detailLoading.value = false; }
}
async function approve() {
  if (!selected.value || working.value || detailLoading.value || error.value) return;
  working.value = true;
  try {
    await props.request("/approvals", { operation: "adopt-claim", space_id: props.spaceId, id: selected.value.id, expected_value: current.value });
    ElMessage.success(t("approvalSubmitted"));
    drawer.value = false;
  } catch (reason) { ElMessage.error(reason instanceof Error ? reason.message : String(reason)); }
  finally { working.value = false; }
}
</script>
<template>
  <section v-loading="loading" class="adoption episteme-panel">
    <el-alert v-if="error && !drawer" :title="error" type="error" show-icon />
    <div class="adoption-table episteme-table-surface">
      <el-table :data="rows" height="100%">
        <el-table-column :label="t('linkedObject')" min-width="180"><template #default="{ row }"><el-button link type="primary" @click="show(row)">{{ row.subject_id }} · {{ row.predicate }}</el-button></template></el-table-column>
        <el-table-column :label="t('claimValue')" min-width="200"><template #default="{ row }">{{ display(parse(row.value_json || row.object_id)) }}</template></el-table-column>
        <el-table-column :label="t('sourceDocument')" prop="documentTitle" min-width="180" show-overflow-tooltip />
        <el-table-column :label="t('state')" width="180"><template #default="{ row }"><el-tooltip :content="stateLabel(row.state)" placement="top"><el-tag size="small" effect="light" :type="['confirmed', 'applied'].includes(row.state) ? 'success' : row.state === 'conflict' ? 'danger' : 'info'">{{ stateLabel(row.state) }}</el-tag></el-tooltip></template></el-table-column>
        <template #empty><KnowledgeEmptyState :description="t('noRecords')" /></template>
      </el-table>
    </div>
    <el-drawer v-model="drawer" class="episteme-overlay" :title="t('factAdoption')" size="min(620px, 100vw)" :close-on-click-modal="!working">
      <div v-loading="detailLoading">
        <el-alert v-if="error" :title="error" type="error" show-icon :closable="false" />
        <el-descriptions v-if="selected" :column="1" border>
          <el-descriptions-item :label="t('linkedObject')">{{ selected.subject_class }} · {{ selected.subject_id }}</el-descriptions-item>
          <el-descriptions-item :label="t('attribute')">{{ selected.predicate }}</el-descriptions-item>
          <el-descriptions-item :label="t('liveValue')">{{ display(current) }}</el-descriptions-item>
          <el-descriptions-item :label="t('claimValue')">{{ display(parse(selected.value_json || selected.object_id)) }}</el-descriptions-item>
          <el-descriptions-item :label="t('citedPassages')"><el-button link type="primary" @click="emit('open', selected.document_id, selected.passage_id)">{{ selected.documentTitle }}</el-button></el-descriptions-item>
          <el-descriptions-item v-if="selected.applied_action_ref" :label="t('executionRef')">{{ selected.applied_action_ref }}</el-descriptions-item>
        </el-descriptions>
        <el-alert v-if="selected?.evidence_state && selected.evidence_state !== 'current'" :title="t('evidence_lost')" type="warning" show-icon :closable="false" />
      </div>
      <template #footer><el-button :disabled="working" @click="drawer = false">{{ t('cancel') }}</el-button><el-button v-if="selected?.state === 'confirmed'" type="primary" :loading="working" :disabled="detailLoading || !!error" @click="approve">{{ t('submitAdoption') }}</el-button></template>
    </el-drawer>
  </section>
</template>
<style scoped>
.adoption { display: flex; min-height: 240px; }
</style>

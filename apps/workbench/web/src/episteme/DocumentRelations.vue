<script setup lang="ts">
import { computed, ref, watch } from "vue";
import { Plus, ArrowRight, Link2 } from "lucide-vue-next";
import type { KnowledgeDocumentRelation } from "@ontomato/contracts/episteme";
import { useKnowledgeLabels } from "./knowledge-links";
const props = defineProps<{ documentId: string; spaceId: string; editable?: boolean; request: (path: string, body?: unknown) => Promise<any> }>();
const emit = defineEmits<{ open: [id: string] }>();
const { text } = useKnowledgeLabels();
const relations = ref<KnowledgeDocumentRelation[]>([]), documents = ref<{ id: string; title: string }[]>([]);
const open = ref(false), busy = ref(false), loading = ref(false), error = ref("");
const target = ref(""), kind = ref<KnowledgeDocumentRelation["kind"]>("related"), note = ref("");
const choices = computed(() => documents.value.filter(document => document.id !== props.documentId));
const kinds = computed(() => ({ related: text("相关", "Related"), references: text("引用", "References"), supplements: text("补充", "Supplements"), supersedes: text("替代", "Supersedes") }));
let generation = 0;
async function load() {
  const current = ++generation;
  error.value = ""; loading.value = true;
  try {
    const result = await props.request("/document-links", { document_id: props.documentId });
    if (current === generation) relations.value = result.relations ?? [];
  } catch (reason) { if (current === generation) error.value = reason instanceof Error ? reason.message : String(reason); }
  finally { if (current === generation) loading.value = false; }
}
watch(() => [props.documentId, props.spaceId], () => { relations.value = []; open.value = false; void load(); }, { immediate: true });
async function create() {
  error.value = ""; target.value = ""; note.value = ""; kind.value = "related"; open.value = true;
  try { documents.value = await props.request(`/documents?space_id=${encodeURIComponent(props.spaceId)}`); }
  catch (reason) { error.value = reason instanceof Error ? reason.message : String(reason); }
}
async function save(relation?: KnowledgeDocumentRelation) {
  if (busy.value || !props.editable) return;
  busy.value = true; error.value = "";
  try {
    await props.request("/actions/save-document-relation", {
      document_id: props.documentId, target_document_id: relation?.targetId ?? target.value,
      kind: relation?.kind ?? kind.value, note: relation?.note ?? note.value, state: relation ? "archived" : "active",
    });
    open.value = false; await load();
  } catch (reason) { error.value = reason instanceof Error ? reason.message : String(reason); }
  finally { busy.value = false; }
}
</script>
<template>
  <section v-loading="loading" class="direct-relations" :aria-label="text('文档间关系', 'Document relationships')">
    <header><div><h3><Link2 :size="16" />{{ text('文档间关系', 'Document relationships') }}</h3><p>{{ text('手动关联同一知识空间中的文档，引用方向按来源 → 目标记录。', 'Link documents in this knowledge space. Direction is recorded from source to target.') }}</p></div><el-button v-if="editable" :disabled="busy" @click="create"><Plus :size="14" />{{ text('添加关系', 'Add relationship') }}</el-button></header>
    <el-alert v-if="error && !open" :title="error" type="error" :closable="false" />
    <div v-for="relation in relations" :key="relation.id" class="relation-row">
      <div class="relation-path"><button @click="emit('open', relation.sourceId)">{{ relation.sourceTitle }}</button><el-tag size="small" effect="plain">{{ kinds[relation.kind] }}</el-tag><ArrowRight :size="14" /><button @click="emit('open', relation.targetId)">{{ relation.targetTitle }}</button><p v-if="relation.note">{{ relation.note }}</p></div>
      <el-button v-if="editable && relation.sourceId === documentId" text :disabled="busy" @click="save(relation)">{{ text('移除', 'Remove') }}</el-button>
    </div>
    <p v-if="!loading && !relations.length" class="relation-empty">{{ text('暂无手动关联，可添加引用、补充、替代或相关文档。', 'No manual links yet. Add references, supplements, replacements or related documents.') }}</p>
    <el-dialog v-model="open" :title="text('添加文档关系', 'Add document relationship')" width="min(520px, 95vw)" append-to-body :close-on-click-modal="false" :close-on-press-escape="!busy" :show-close="!busy">
      <el-form label-position="top" :disabled="busy" class="relation-form" @submit.prevent="save()">
        <el-alert v-if="error" :title="error" type="error" :closable="false" />
        <el-form-item :label="text('关系类型', 'Relationship type')"><el-select v-model="kind"><el-option v-for="(label, value) in kinds" :key="value" :value="value" :label="label" /></el-select></el-form-item>
        <el-form-item :label="text('目标文档', 'Target document')" required><el-select v-model="target" filterable :placeholder="text('搜索并选择文档', 'Find a document')"><el-option v-for="document in choices" :key="document.id" :value="document.id" :label="document.title" /></el-select></el-form-item>
        <el-form-item :label="text('关系说明', 'Note')"><el-input v-model="note" type="textarea" :rows="3" maxlength="1000" show-word-limit /></el-form-item>
        <p class="relation-empty">{{ text('关系只记录文档间的联系；“替代”不会自动下线旧文档。', 'Relationships describe connections. “Supersedes” does not automatically take the old document offline.') }}</p>
      </el-form>
      <template #footer><el-button :disabled="busy" @click="open = false">{{ text('取消', 'Cancel') }}</el-button><el-button type="primary" :loading="busy" :disabled="!target" @click="save()">{{ text('保存', 'Save') }}</el-button></template>
    </el-dialog>
  </section>
</template>
<style scoped>
.direct-relations { margin-bottom: var(--spacing-xl); padding-bottom: var(--spacing-lg); border-bottom: 1px solid var(--el-border-color-lighter); }
header { display: flex; justify-content: space-between; align-items: flex-start; gap: var(--spacing-md); }
h3 { display: flex; align-items: center; gap: 8px; margin: 0; font-size: var(--text-sm); }
header p, .relation-empty { color: var(--el-text-color-secondary); font-size: var(--text-xs); line-height: 1.7; }
.relation-row { display: flex; align-items: center; justify-content: space-between; gap: 12px; padding: 12px 0; border-bottom: 1px solid var(--el-border-color-lighter); }
.relation-path { display: flex; flex-wrap: wrap; align-items: center; gap: 8px; min-width: 0; font-size: var(--text-sm); }
.relation-path button { border: 0; padding: 0; background: none; color: var(--el-color-primary); font: inherit; cursor: pointer; overflow-wrap: anywhere; }
.relation-path p { flex-basis: 100%; margin: 0; color: var(--el-text-color-secondary); font-size: var(--text-xs); white-space: pre-wrap; }
.relation-form { display: flex; flex-direction: column; gap: var(--spacing-lg); }
.relation-form :deep(.el-form-item) { margin-bottom: 0; }
.relation-form .relation-empty { margin: 0; }
</style>

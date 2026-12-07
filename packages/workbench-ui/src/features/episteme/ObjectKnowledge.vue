<script setup lang="ts">
import { computed, ref, watch } from "vue";
import { useI18n } from "vue-i18n";
import { FileText, ArrowUpRight } from "lucide-vue-next";
import { apiPost } from "../../utils/api";

const props = defineProps<{ spaceId: string; className: string; objectId: string }>();
const emit = defineEmits<{ open: [value: { documentId: string; passageId: string; versionId: string }] }>();
const { locale } = useI18n();
const zh = computed(() => locale.value.startsWith("zh"));
const text = (cn: string, en: string) => zh.value ? cn : en;
const loading = ref(false), error = ref("");
const empty = () => ({ passages: [] as Record<string, any>[], documentClaims: [] as Record<string, any>[], propertyReferences: {} as Record<string, string[]> });
const knowledge = ref(empty());
const hasKnowledge = computed(() => knowledge.value.passages.length || knowledge.value.documentClaims.length || Object.keys(knowledge.value.propertyReferences).length);
let generation = 0;
watch(() => [props.spaceId, props.className, props.objectId], async () => {
  const current = ++generation;
  knowledge.value = empty(); error.value = ""; loading.value = false;
  if (!props.spaceId || !props.className || !props.objectId) return;
  loading.value = true;
  try {
    const result = await apiPost("/episteme/object-knowledge", { space_id: props.spaceId, class_name: props.className, object_id: props.objectId });
    if (current === generation) knowledge.value = result;
  } catch (reason) {
    if (current === generation) error.value = reason instanceof Error ? reason.message : String(reason);
  } finally { if (current === generation) loading.value = false; }
}, { immediate: true });
function claimValue(value: unknown) {
  if (typeof value !== "string") return String(value ?? "");
  try { const parsed = JSON.parse(value); return typeof parsed === "object" ? Object.entries(parsed).map(([key, item]) => `${key}: ${item}`).join(" · ") : String(parsed); } catch { return value; }
}
</script>

<template>
  <section v-loading="loading" class="object-knowledge" :aria-label="text('相关知识', 'Related knowledge')">
    <el-alert v-if="error" type="error" :title="error" :closable="false" show-icon />
    <el-empty v-else-if="!loading && !hasKnowledge" :description="text('暂无已确认的相关知识', 'No confirmed knowledge yet')"><p>{{ text('确认对象提及或属性挂载后，相关证据将显示在这里', 'Confirmed object mentions and property references will appear here') }}</p></el-empty>
    <template v-if="knowledge.passages.length"><h3>{{ text('关联段落', 'Linked passages') }} <span>{{ knowledge.passages.length }}</span></h3><article v-for="passage in knowledge.passages" :key="passage.id" class="passage"><p>{{ passage.text }}</p><button class="source-link" @click="emit('open', { documentId: passage.document_id, passageId: passage.id, versionId: passage.version_id })"><FileText :size="15" />{{ text('查看出处', 'View source') }}<ArrowUpRight :size="14" /></button></article></template>
    <template v-if="knowledge.documentClaims.length"><h3>{{ text('文档声称', 'Document claims') }} <span>{{ knowledge.documentClaims.length }}</span></h3><article v-for="claim in knowledge.documentClaims" :key="claim.id" class="claim"><strong>{{ claim.predicate }}</strong><p>{{ claimValue(claim.value_json || claim.object_id) }}</p><el-tag v-if="claim.state" effect="plain" size="small">{{ claim.state === 'confirmed' ? text('已确认', 'Confirmed') : claim.state === 'proposed' ? text('待审阅', 'Proposed') : text('已驳回', 'Rejected') }}</el-tag></article></template>
    <template v-if="Object.keys(knowledge.propertyReferences).length"><h3>{{ text('属性引用', 'Property references') }}</h3><div v-for="(references, property) in knowledge.propertyReferences" :key="property" class="property-row"><strong>{{ property }}</strong><span>{{ references.length }} {{ text('条段落引用', 'passage references') }}</span></div></template>
  </section>
</template>

<style scoped>
.object-knowledge { padding: 0; min-height: 180px; color: var(--el-text-color-primary); }
h3 { display: flex; align-items: center; gap: 8px; font-size: var(--text-base); font-weight: 500; margin: 20px 0 4px; }
h3 span { color: var(--el-text-color-secondary); font-size: var(--text-sm); }
.passage, .claim { border-bottom: 1px solid var(--el-border-color-lighter); padding: 12px 0 16px; }
p { white-space: pre-wrap; overflow-wrap: anywhere; font-size: var(--text-reading, 15px); line-height: var(--leading-reading, 26px); }
.source-link { display: inline-flex; gap: 6px; align-items: center; border: 0; padding: 0; background: none; color: var(--el-color-primary); font: inherit; font-size: var(--text-sm); cursor: pointer; }
.source-link:hover { text-decoration: underline; }
.source-link:focus-visible { outline: 2px solid var(--el-color-primary); outline-offset: 4px; }
.property-row { display: flex; justify-content: space-between; gap: 16px; padding: 12px 0; border-bottom: 1px solid var(--el-border-color-lighter); font-size: var(--text-sm); }
.property-row span, .el-empty p { color: var(--el-text-color-secondary); font-size: var(--text-sm); }
</style>

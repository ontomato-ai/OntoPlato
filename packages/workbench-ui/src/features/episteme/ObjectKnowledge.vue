<script setup lang="ts">
import { computed, ref, watch } from "vue";
import { useI18n } from "vue-i18n";
import { FileText, ArrowUpRight } from "lucide-vue-next";
import { knowledgeAnswerSchema } from "@ontomato/contracts/episteme";
import { apiPost } from "../../utils/api";

const props = defineProps<{ spaceId: string; className: string; objectId: string; showFacts?: boolean }>();
const emit = defineEmits<{ open: [value: { documentId: string; passageId: string; versionId: string }] }>();
const { locale } = useI18n();
const zh = computed(() => locale.value.startsWith("zh"));
const text = (cn: string, en: string) => zh.value ? cn : en;
const loading = ref(false), error = ref("");
const empty = () => ({ passages: [] as Record<string, any>[], documentClaims: [] as Record<string, any>[], propertyReferences: {} as Record<string, string[]>, summary: undefined as { context_json: string } | undefined });
const knowledge = ref(empty());
const facts = ref<{ name: string; label?: string; value: unknown }[]>([]);
const relationships = ref<{ class_name: string; object_id: string; relationship: string }[]>([]);
const factError = ref("");
const summary = computed(() => {
  try {
    const parsed = knowledgeAnswerSchema.shape.sentences.safeParse(JSON.parse(knowledge.value.summary?.context_json || "{}").sentences);
    return parsed.success ? parsed.data : [];
  } catch { return []; }
});
const hasKnowledge = computed(() => summary.value.length || knowledge.value.passages.length || knowledge.value.documentClaims.length || Object.keys(knowledge.value.propertyReferences).length);
let generation = 0;
watch(() => [props.spaceId, props.className, props.objectId], async () => {
  const current = ++generation;
  knowledge.value = empty(); facts.value = []; relationships.value = []; factError.value = ""; error.value = ""; loading.value = false;
  if (!props.spaceId || !props.className || !props.objectId) return;
  loading.value = true;
  try {
    const object = { class_name: props.className, object_id: props.objectId };
    const [knowledgeResult, factResult] = await Promise.allSettled([
      apiPost("/episteme/object-knowledge", { ...object, space_id: props.spaceId }),
      props.showFacts ? apiPost("/episteme/object-facts", { ...object, include_relationships: true }) : Promise.resolve(null),
    ]);
    if (current !== generation) return;
    if (factResult.status === "fulfilled") {
      facts.value = factResult.value?.properties ?? [];
      relationships.value = factResult.value?.relationships ?? [];
    }
    else factError.value = text("暂时无法读取业务属性", "Business properties are unavailable");
    if (knowledgeResult.status === "rejected") throw knowledgeResult.reason;
    knowledge.value = knowledgeResult.value;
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
    <el-alert v-if="factError" type="warning" :title="factError" show-icon :closable="false" />
    <template v-if="facts.length">
      <h3>{{ text('当前业务事实', 'Current business facts') }}</h3>
      <dl class="live-facts"><div v-for="fact in facts" :key="fact.name">
        <dt>{{ fact.label || fact.name }}</dt>
        <dd>{{ typeof fact.value === 'object' ? JSON.stringify(fact.value) : String(fact.value) }}</dd>
      </div></dl>
    </template>
    <template v-if="relationships.length">
      <h3>{{ text('当前业务关系', 'Current business relationships') }}</h3>
      <div v-for="row in relationships" :key="JSON.stringify(row)" class="property-row">
        <strong>{{ row.relationship }}</strong><span>{{ row.object_id }}</span>
      </div>
    </template>
    <el-alert v-if="error" type="error" :title="error" :closable="false" show-icon />
    <el-empty v-else-if="!loading && !hasKnowledge" :description="text('暂无已确认的相关知识', 'No confirmed knowledge yet')"><p>{{ text('确认对象提及或属性挂载后，相关证据将显示在这里', 'Confirmed object mentions and property references will appear here') }}</p></el-empty>
    <template v-if="summary.length">
      <h3>{{ text('对象知识综述', 'Object knowledge summary') }}</h3>
      <article class="passage">
        <div v-for="(sentence, index) in summary" :key="index">
          <p>{{ sentence.text }}</p>
          <el-button v-for="source in sentence.citations.filter(item => item.documentId && item.versionId)" :key="source.id" link type="primary"
            @click="emit('open', { documentId: source.documentId!, passageId: source.id, versionId: source.versionId! })">{{ source.title }}</el-button>
        </div>
      </article>
    </template>
    <template v-if="knowledge.passages.length"><h3>{{ text('关联段落', 'Linked passages') }} <span>{{ knowledge.passages.length }}</span></h3><article v-for="passage in knowledge.passages" :key="passage.id" class="passage"><p>{{ passage.text }}</p><button class="source-link" @click="emit('open', { documentId: passage.document_id, passageId: passage.id, versionId: passage.version_id })"><FileText :size="15" />{{ text('查看出处', 'View source') }}<ArrowUpRight :size="14" /></button></article></template>
    <template v-if="knowledge.documentClaims.length"><h3>{{ text('文档声称', 'Document claims') }} <span>{{ knowledge.documentClaims.length }}</span></h3><article v-for="claim in knowledge.documentClaims" :key="claim.id" class="claim"><strong>{{ claim.predicate }}</strong><p>{{ claimValue(claim.value_json || claim.object_id) }}</p><el-tag v-if="claim.state" effect="light" :type="claim.state === 'confirmed' ? 'success' : 'info'" size="small">{{ claim.state === 'confirmed' ? text('已确认', 'Confirmed') : claim.state === 'proposed' ? text('待审阅', 'Proposed') : text('已驳回', 'Rejected') }}</el-tag></article></template>
    <template v-if="Object.keys(knowledge.propertyReferences).length"><h3>{{ text('属性引用', 'Property references') }}</h3><div v-for="(references, property) in knowledge.propertyReferences" :key="property" class="property-row"><strong>{{ property }}</strong><span>{{ references.length }} {{ text('条段落引用', 'passage references') }}</span></div></template>
  </section>
</template>

<style scoped>
.object-knowledge { padding: 0; min-height: 180px; color: var(--el-text-color-primary); }
h3 { display: flex; align-items: center; gap: var(--manager-control-gap, var(--spacing-sm)); font-size: var(--text-base); font-weight: var(--font-semibold); margin: var(--manager-module-gap, var(--spacing-lg)) 0 var(--manager-content-gap, var(--spacing-lg)); }
h3:first-child { margin-top: 0; }
h3 span { color: var(--el-text-color-secondary); font-size: var(--text-sm); }
.live-facts { display: grid; grid-template-columns: repeat(auto-fit, minmax(min(100%, 220px),1fr)); margin: var(--manager-control-gap, var(--spacing-sm)) 0 var(--manager-content-gap, var(--spacing-lg)); border: 1px solid var(--el-border-color); border-radius: var(--radius-md); overflow: hidden; }
.live-facts > div { padding: var(--spacing-sm) var(--spacing-md); border-bottom: 1px solid var(--el-border-color-lighter); min-width: 0; }
.live-facts dt { color: var(--el-text-color-secondary); font-size: var(--text-sm); }
.live-facts dd { margin: var(--spacing-xs) 0 0; overflow-wrap: anywhere; }
.passage, .claim { border-bottom: 1px solid var(--el-border-color-lighter); padding: var(--manager-content-gap, var(--spacing-lg)) 0; }
p { margin: 0 0 var(--manager-control-gap, var(--spacing-sm)); white-space: pre-wrap; overflow-wrap: anywhere; font-size: var(--text-reading, 15px); line-height: var(--leading-reading, 26px); }
.source-link { display: inline-flex; gap: 6px; align-items: center; border: 0; padding: 0; background: none; color: var(--el-color-primary); font: inherit; font-size: var(--text-sm); cursor: pointer; }
.source-link:hover { text-decoration: underline; }
.source-link:focus-visible { outline: 2px solid var(--el-color-primary); outline-offset: 4px; }
.property-row { display: flex; justify-content: space-between; gap: var(--manager-content-gap, var(--spacing-lg)); padding: var(--manager-content-gap, var(--spacing-lg)) 0; border-bottom: 1px solid var(--el-border-color-lighter); font-size: var(--text-sm); }
.property-row span, .el-empty p { color: var(--el-text-color-secondary); font-size: var(--text-sm); }
</style>

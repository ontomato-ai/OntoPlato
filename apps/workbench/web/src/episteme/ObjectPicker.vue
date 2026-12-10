<script lang="ts">
export interface KnowledgeObjectType { name: string; label: string; properties: { name: string; label: string }[] }
</script>
<script setup lang="ts">
import { computed, onBeforeUnmount, ref, watch } from "vue";
import { getToken, getApiKey } from "@ontomato/platform-auth";
import { readRuntimeConfig } from "@ontomato/platform-web";
import { useEpistemeText } from "./text";
const className = defineModel<string>("className", { required: true });
const objectId = defineModel<string>("objectId", { required: true });
const propertyName = defineModel<string>("propertyName", { default: "" });
const props = withDefaults(defineProps<{ requireObject?: boolean; showProperty?: boolean; requireProperty?: boolean; required?: boolean; objectTypes?: KnowledgeObjectType[]; lazy?: boolean }>(), { requireObject: true, showProperty: false, requireProperty: false, required: true, lazy: false });
const emit = defineEmits<{ error: [message: string] }>();
const t = useEpistemeText();
const types = ref<KnowledgeObjectType[]>([]);
const options = ref<{ id: string; label: string; description: string }[]>([]), loading = ref(false);
let generation = 0, timer: ReturnType<typeof setTimeout> | undefined;
async function request(path: string, body?: unknown) {
  const token = getToken(), key = getApiKey();
  const response = await fetch(`${readRuntimeConfig().apiBase}/episteme${path}`, { method: body ? "POST" : "GET",
    headers: { ...(key ? { "X-API-Key": key } : token ? { tk: token } : {}), "Content-Type": "application/json" },
    ...(body ? { body: JSON.stringify(body) } : {}) });
  const data = await response.json();
  if (!response.ok) throw new Error(data.error?.message ?? t("requestFailed"));
  return data;
}
const selectedType = computed(() => types.value.find(type => type.name === className.value));
async function search(query = "") {
  const current = ++generation;
  if (!className.value) { options.value = []; return; }
  loading.value = true;
  try {
    const data = await request("/object-options", { class_name: className.value, query, limit: 30 });
    if (current === generation) options.value = data.items;
  } catch (error) { if (current === generation) emit("error", error instanceof Error ? error.message : String(error)); }
  finally { if (current === generation) loading.value = false; }
}
function remoteSearch(query: string) { if (timer) clearTimeout(timer); timer = setTimeout(() => void search(query), 250); }
watch(className, () => { generation++; if (timer) clearTimeout(timer); loading.value = false; objectId.value = ""; propertyName.value = ""; options.value = []; if (props.requireObject && !props.lazy) void search(); });
watch(() => props.objectTypes, data => { if (data) types.value = data; }, { immediate: true });
if (!props.objectTypes) void request("/object-types").then(data => { types.value = data; if (className.value && !props.lazy) void search(); }).catch(error => emit("error", String(error)));
onBeforeUnmount(() => { generation++; if (timer) clearTimeout(timer); });
defineExpose({ selectedType });
</script>
<template>
  <el-form-item :label="t('className')" :required="props.required"><el-select v-model="className" :value-on-clear="''" filterable :placeholder="t('chooseType')" clearable><el-option v-for="type in types" :key="type.name" :value="type.name" :label="type.label || type.name" /></el-select></el-form-item>
  <el-form-item v-if="props.requireObject" :label="t('linkedObject')" :required="props.required"><el-select v-model="objectId" :value-on-clear="''" filterable remote :remote-method="remoteSearch" :loading="loading" :disabled="!className" :placeholder="t('searchObject')" clearable @visible-change="(open: boolean) => { if (open && !options.length) search(); }"><el-option v-for="item in options" :key="item.id" :value="String(item.id)" :label="item.label"><div class="object-option"><span>{{ item.label }}</span><small>{{ item.description || item.id }}</small></div></el-option><el-option v-if="objectId && !options.some(item => String(item.id) === objectId)" :value="objectId" :label="objectId" /></el-select></el-form-item>
  <el-form-item v-if="props.showProperty" :label="t('property')" :required="props.requireProperty"><el-select v-model="propertyName" :value-on-clear="''" filterable clearable :disabled="!className" :placeholder="t(props.requireProperty ? 'chooseProperty' : 'optional')"><el-option v-for="property in selectedType?.properties ?? []" :key="property.name" :value="property.name" :label="property.label || property.name" /></el-select></el-form-item>
</template>
<style scoped>
.el-select { width: 100%; min-width: 0; }
.object-option { display: flex; align-items: center; justify-content: space-between; gap: 16px; }
.object-option > span { overflow: hidden; text-overflow: ellipsis; }
.object-option small { flex-shrink: 0; max-width: 50%; color: var(--el-text-color-secondary); overflow: hidden; text-overflow: ellipsis; }
</style>

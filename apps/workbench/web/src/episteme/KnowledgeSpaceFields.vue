<script setup lang="ts">
import { onMounted, ref } from "vue";
import { Plus, Trash2 } from "lucide-vue-next";
import { nodeApiRequest } from "@ontomato/platform-core/utils/api";
import KnowledgeMemberPicker from "./KnowledgeMemberPicker.vue";
import { useKnowledgeLabels } from "./knowledge-links";

export interface KnowledgeSpaceDraft {
  title: string;
  scope_type: string;
  organization_id: string;
  include_descendants: boolean;
  access_json: { kind: string; id: string; role: string; include_descendants?: boolean }[];
  document_ids: string[];
}
const model = defineModel<KnowledgeSpaceDraft>({ required: true });
const props = defineProps<{ request: (path: string) => Promise<any>; existing?: boolean }>();
const { text } = useKnowledgeLabels();
const organizations = ref<{ id: string; name: string }[]>([]);
const documents = ref<{ id: string; title: string; space_id: string }[]>([]);
const loadError = ref("");
const originalType = model.value.scope_type;
const kinds = [
  ...(props.existing && originalType === "legacy" ? [{ value: "legacy", label: text("历史知识空间（保持原权限）", "Legacy (keep existing access)"), description: text("保留原有平台数据权限；选择其他类型后启用知识空间权限继承。", "Preserve existing data policies, or choose a type to enable space access inheritance.") }] : []),
  { value: "personal", label: text("个人知识空间", "Personal"), description: text("默认仅自己可见，可按需共享。", "Private to you unless explicitly shared.") },
  { value: "department", label: text("部门知识空间", "Department"), description: text("组织成员可查看与维护，成员变更自动生效。", "Organization members can read and contribute; membership changes apply automatically.") },
  { value: "enterprise", label: text("企业共享知识空间", "Company shared"), description: text("当前数据域成员可读，维护权限单独授予。", "Domain members can read; contribution requires an explicit grant.") },
  { value: "scenario", label: text("场景知识范围", "Scenario scope"), description: text("圈选已有文档，不复制原文，也不扩大原文访问权限。", "Select existing documents without copying them or expanding their access.") },
];
async function loadOrganizations(): Promise<{ id: string; name: string }[]> {
  const response = await nodeApiRequest("/api/data-query/platform/governance/organization", {
    method: "POST", body: "{}",
  });
  const payload = await response.json() as { units?: { id: string; name: string }[] };
  return (payload.units ?? []).map(unit => ({ id: unit.id, name: unit.name }));
}
onMounted(async () => {
  const results = await Promise.allSettled([loadOrganizations(), props.request("/scope-documents")]);
  if (results[0].status === "fulfilled") organizations.value = results[0].value;
  if (results[1].status === "fulfilled") documents.value = results[1].value;
  if (results.some(result => result.status === "rejected")) loadError.value = text("部分选项未能加载，请关闭后重试。", "Some options could not be loaded. Close and retry.");
});
</script>

<template>
  <div class="knowledge-space-fields">
    <el-alert v-if="loadError" :title="loadError" type="error" :closable="false" />
    <el-form-item :label="text('知识空间名称', 'Knowledge space name')" required><el-input v-model="model.title" maxlength="200" show-word-limit /></el-form-item>
    <el-form-item :label="text('知识范围类型', 'Scope type')" required>
      <el-select v-model="model.scope_type" :disabled="existing && originalType !== 'legacy'" :aria-label="text('知识范围类型', 'Scope type')"><el-option v-for="kind in kinds" :key="kind.value" :value="kind.value" :label="kind.label" :disabled="existing && kind.value === 'scenario'" /></el-select>
      <p class="field-hint">{{ kinds.find(kind => kind.value === model.scope_type)?.description }}</p>
    </el-form-item>
    <template v-if="model.scope_type === 'department'">
      <el-form-item :label="text('所属部门', 'Organization')" required><el-select v-model="model.organization_id" filterable :aria-label="text('所属部门', 'Organization')"><el-option v-for="org in organizations" :key="org.id" :value="org.id" :label="org.name" /></el-select></el-form-item>
      <el-checkbox v-model="model.include_descendants">{{ text('包含下级部门成员', 'Include members of descendant organizations') }}</el-checkbox>
    </template>
    <el-form-item v-if="model.scope_type === 'scenario'" :label="text('选入场景的文档', 'Documents in this scenario')">
      <el-select v-model="model.document_ids" multiple filterable collapse-tags collapse-tags-tooltip :aria-label="text('选入场景的文档', 'Documents in this scenario')"><el-option v-for="doc in documents" :key="doc.id" :value="doc.id" :label="doc.title" /></el-select>
      <p class="field-hint">{{ text('每次检索仍检查来源权限；来源撤权后，该文档会自动不可用。', 'Source access is checked on every retrieval. Revoked documents become unavailable automatically.') }}</p>
    </el-form-item>
    <section class="space-sharing">
      <div class="sharing-heading"><strong>{{ text('额外共享权限', 'Additional access') }}</strong><el-button text :icon="Plus" @click="model.access_json.push({kind:'user',id:'',role:'reader'})">{{ text('添加', 'Add') }}</el-button></div>
      <p v-if="!model.access_json.length" class="field-hint">{{ text('未额外共享。创建者始终拥有管理权限。', 'No additional access. The creator retains management access.') }}</p>
      <div v-for="(grant, index) in model.access_json" :key="index" class="sharing-row">
        <el-select v-model="grant.kind" :aria-label="text('共享对象类型', 'Recipient type')" @change="grant.id = ''"><el-option value="user" :label="text('成员', 'Member')" /><el-option value="organization" :label="text('部门', 'Organization')" /></el-select>
        <KnowledgeMemberPicker v-if="grant.kind === 'user'" v-model="grant.id" />
        <el-select v-else v-model="grant.id" filterable :aria-label="text('共享部门', 'Shared organization')"><el-option v-for="org in organizations" :key="org.id" :value="org.id" :label="org.name" /></el-select>
        <el-select v-model="grant.role" :aria-label="text('共享权限', 'Access role')"><el-option value="reader" :label="text('可查看', 'Reader')" /><el-option value="contributor" :label="text('可维护', 'Contributor')" /><el-option value="manager" :label="text('可管理', 'Manager')" /></el-select>
        <el-checkbox v-if="grant.kind === 'organization'" v-model="grant.include_descendants" class="sharing-descendants">{{ text('包含下级部门成员', 'Include descendant members') }}</el-checkbox>
        <el-button text :icon="Trash2" :aria-label="text('移除共享', 'Remove access')" @click="model.access_json.splice(index, 1)" />
      </div>
    </section>
  </div>
</template>

<style scoped>
.knowledge-space-fields { display: grid; gap: var(--spacing-lg); }
.knowledge-space-fields :deep(.el-form-item) { margin-bottom: 0; }
.el-select { width: 100%; }
.field-hint { margin: var(--spacing-xs) 0 0; color: var(--el-text-color-secondary); font-size: var(--text-xs); line-height: var(--leading-base); }
.space-sharing { border-top: 1px solid var(--el-border-color-lighter); padding-top: var(--spacing-md); }
.sharing-heading { display: flex; align-items: center; justify-content: space-between; }
.sharing-heading strong { font-size: var(--text-sm); font-weight: var(--font-medium); }
.sharing-row > .el-button { grid-column: 4; grid-row: 1; }
.sharing-descendants { grid-column: 2 / 4; }
.sharing-row { display: grid; grid-template-columns: 88px minmax(0, 1fr) 108px 28px; gap: var(--spacing-sm); align-items: start; margin-top: var(--spacing-sm); }
@media (max-width: 540px) {
  .sharing-row { grid-template-columns: 80px minmax(0, 1fr); }
  .sharing-row > .el-button { grid-column: 1; grid-row: auto; }
  .sharing-descendants { grid-column: 1 / -1; }
}
</style>

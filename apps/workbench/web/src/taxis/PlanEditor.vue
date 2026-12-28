<script setup lang="ts">
import { computed, ref, watch } from "vue";
import { ElAlert, ElButton, ElInput, ElFormItem, ElOption, ElSelect } from "element-plus";
import { text } from "./text";
import ExecutionPicker from "./ExecutionPicker.vue";
import {
  editNode,
  executionLabel,
  memberDefault,
  nodeExecution,
  resourceFor,
  type Resource,
  type Plan,
  type WorkNode,
} from "./execution";
import type { Choice } from "./presentation";
import type { Row } from "./projects";

const props = defineProps<{
  source: string;
  resources: Resource[];
  members: Row[];
  workers: Choice[];
  reviewers: Choice[];
}>();
const emit = defineEmits<{ "update:source": [source: string] }>();
const index = ref(0);
const plan = computed<Plan | undefined>(() => {
  try {
    const value = JSON.parse(props.source);
    if (Array.isArray(value?.tasks) && value.tasks.every((t: WorkNode) => t && typeof t.key === "string")) return value;
  } catch {
    /* The JSON editor remains available while typing. */
  }
  return undefined;
});
const node = computed(() => plan.value?.tasks[index.value]);
const current = computed(() => resourceFor(props.resources, node.value?.execution));
const defaultLabel = computed(() =>
  executionLabel(props.resources, memberDefault(props.members.find((m) => m.actor_id === node.value?.assignee))),
);
const replacements = computed(() => plan.value?.changes?.filter((c) => c.action === "replace").map((c) => c.key));
function write(plan: Plan) {
  emit("update:source", JSON.stringify(plan, null, 2));
}
function add() {
  if (!plan.value) return;
  const tasks = plan.value.tasks;
  let n = tasks.length + 1;
  while (tasks.some((t) => t.key === "W" + n)) n++;
  index.value = tasks.length;
  write({ ...plan.value, tasks: [...tasks, { key: "W" + n, title: "", assignee: "", reviewer: "" }] });
}
function update(patch: Partial<WorkNode>) {
  if (plan.value && node.value) write(editNode(plan.value, index.value, patch));
}
function workflowField(key: "targetId" | "businessVersion", value: string) {
  if (node.value?.workflow) update({ workflow: { ...node.value.workflow, [key]: value } });
}
const invalidMapping = ref<string>();
const inputError = computed(() => invalidMapping.value !== undefined);
watch(
  () => node.value?.workflow?.workflowId,
  () => {
    invalidMapping.value = undefined;
  },
);
function inputs(value: string) {
  if (!node.value?.workflow) return;
  invalidMapping.value = value;
  try {
    const inputs = JSON.parse(value || "{}");
    const object = (entry: unknown) => entry !== null && typeof entry === "object" && !Array.isArray(entry);
    if (!object(inputs) || !Object.values(inputs).every(object)) return;
    update({ workflow: { ...node.value.workflow, inputs } });
    invalidMapping.value = undefined;
  } catch {
    // Keep the in-progress text in the editor until it is a complete mapping.
  }
}
defineExpose({ inputError });
</script>
<template>
  <div v-if="plan" class="nodes">
    <el-select
      :model-value="node ? index : undefined"
      :aria-label="text('工作节点')"
      filterable
      :disabled="inputError"
      @change="index = $event"
    >
      <el-option
        v-for="(task, i) in plan.tasks"
        :key="i"
        :value="i"
        :label="[task.key, task.title].filter(Boolean).join(' · ')"
      />
    </el-select>
    <el-button :disabled="inputError" @click="add">{{ text("添加节点") }}</el-button>
  </div>
  <template v-if="node">
    <el-form-item :label="text('工作名称')"
      ><el-input :model-value="node.title" @update:model-value="update({ title: $event })"
    /></el-form-item>
    <div class="participants">
      <el-form-item :label="text('责任人')">
        <el-select :model-value="node.assignee" filterable @change="update({ assignee: $event })">
          <el-option v-for="person in workers" :key="person.value" :value="person.value" :label="person.label" />
        </el-select>
      </el-form-item>
      <el-form-item :label="text('验收人')">
        <el-select :model-value="node.reviewer" filterable @change="update({ reviewer: $event })">
          <el-option
            v-for="person in reviewers"
            :key="person.value"
            :disabled="person.value === node.assignee"
            :value="person.value"
            :label="person.label"
          />
        </el-select>
      </el-form-item>
    </div>
    <execution-picker
      :key="index"
      node
      :actor="node.assignee || ''"
      :resources="resources"
      :default-label="defaultLabel"
      :model-value="node.execution"
      @update:model-value="update(nodeExecution(node, $event, resources))"
    />
    <div v-if="node.workflow" class="workflow">
      <p>
        {{ text("业务对象类型") }} · {{ node.workflow.targetClass }} · {{ text("版本") }} {{ node.workflow.version }}
      </p>
      <p v-if="current?.workflow">{{ text("人工审批节点") }} · {{ current.workflow.decisionNode }}</p>
      <div class="participants">
        <el-form-item :label="text('业务对象标识')">
          <el-input :model-value="node.workflow.targetId" @update:model-value="workflowField('targetId', $event)" />
        </el-form-item>
        <el-form-item :label="text('业务版本')">
          <el-input
            :model-value="node.workflow.businessVersion"
            @update:model-value="workflowField('businessVersion', $event)"
          />
        </el-form-item>
      </div>
      <el-form-item :label="text('节点输入映射（JSON）')" :error="inputError ? text('请检查输入映射') : undefined">
        <el-input
          type="textarea"
          :model-value="invalidMapping ?? JSON.stringify(node.workflow.inputs ?? {}, null, 2)"
          @update:model-value="inputs"
        />
      </el-form-item>
    </div>
    <el-alert
      v-if="replacements?.length"
      type="warning"
      :closable="false"
      :title="text('批准后将替换以下工作') + ' · ' + replacements.join(', ')"
    />
  </template>
  <details :open="!plan">
    <summary>{{ text("工作图 JSON（tasks、changes）") }}</summary>
    <el-input
      type="textarea"
      :rows="8"
      :model-value="source"
      @update:model-value="
        emit('update:source', $event);
        invalidMapping = undefined;
      "
    />
    <small>{{ text("可用 @姓名 指定责任人和验收人，同名时请在技术详情中查看成员标识。") }}</small>
  </details>
</template>
<style scoped>
.nodes,
.participants {
  display: grid;
  grid-template-columns: 1fr auto;
  gap: 14px;
}
.nodes {
  margin-block: 8px 18px;
}
.participants {
  grid-template-columns: repeat(2, minmax(0, 1fr));
}
.workflow {
  padding: 4px 14px 2px;
  background: var(--el-fill-color-light);
  border-radius: 8px;
  font-size: 14px;
  margin-bottom: 16px;
}
summary {
  cursor: pointer;
  color: var(--el-text-color-regular);
  font-size: 13px;
  margin-block: 14px 8px;
}
small {
  color: var(--el-text-color-secondary);
}
</style>

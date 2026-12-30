<script setup lang="ts">
import { computed, ref, watch } from "vue";
import { ElAlert, ElButton, ElInput, ElInputNumber, ElFormItem, ElOption, ElSelect } from "element-plus";
import { text } from "./text";
import ExecutionPicker from "./ExecutionPicker.vue";
import {
  editNode,
  newTask,
  predecessors,
  prerequisiteInputs,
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
  initialIndex?: number;
}>();
const emit = defineEmits<{ "update:source": [source: string] }>();
const index = ref(props.initialIndex ?? 0);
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
const sources = computed(() => (plan.value && node.value ? predecessors(plan.value.tasks, node.value) : []));
const selectedSources = computed(() => [
  ...new Set(node.value?.inputs?.flatMap((i) => (i.from ? [i.from] : [])) ?? []),
]);
function selectSources(keys: string[]) {
  if (plan.value && node.value) update({ inputs: prerequisiteInputs(plan.value.tasks, node.value, keys) });
}
function assign(assignee: string) {
  if (!node.value) return;
  const reviewer = node.value.reviewer === assignee ? "" : node.value.reviewer;
  update({ assignee, reviewer });
}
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
  index.value = tasks.length;
  write({ ...plan.value, tasks: [...tasks, newTask(plan.value)] });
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
function validate() {
  if (!plan.value) throw Error(text("请检查工作图 JSON 格式"));
  if (inputError.value) throw Error(text("请检查输入映射"));
  const problem = plan.value.tasks.findIndex(
    (t) => !t.title?.trim() || (!t.assignee && !t.requiredSkills?.length) || !t.reviewer || t.assignee === t.reviewer,
  );
  if (problem >= 0) {
    index.value = problem;
    throw Error(text("请填写工作名称，并选择不同的责任人和验收人。"));
  }
}
defineExpose({ validate });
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
    <el-button :disabled="inputError" @click="add">{{ text("添加工作") }}</el-button>
  </div>
  <template v-if="node">
    <el-form-item :label="text('工作名称')" required
      ><el-input
        :model-value="node.title"
        :placeholder="text('例如，核对上月夜间用电量')"
        @update:model-value="update({ title: $event })"
    /></el-form-item>
    <div class="participants">
      <el-form-item :label="text('责任人')" :required="!node.requiredSkills?.length">
        <el-select
          :model-value="node.assignee || undefined"
          filterable
          :placeholder="text('谁负责交付')"
          @change="assign"
        >
          <el-option v-for="person in workers" :key="person.value" :value="person.value" :label="person.label" />
        </el-select>
      </el-form-item>
      <el-form-item :label="text('验收人')" required>
        <el-select
          :model-value="node.reviewer || undefined"
          filterable
          :placeholder="text('由另一人检查成果')"
          @change="update({ reviewer: $event })"
        >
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
    <el-form-item :label="text('验收标准')">
      <el-input
        type="textarea"
        :rows="2"
        maxlength="2000"
        :model-value="node.criteria"
        :placeholder="text('例如，列出两项措施、每月预计节电量和责任人')"
        @update:model-value="update({ criteria: $event.trim() ? $event : undefined })"
      />
    </el-form-item>
    <el-form-item v-if="sources.length || selectedSources.length" :label="text('开始前需要哪些工作通过验收？')">
      <el-select
        multiple
        :model-value="selectedSources"
        :placeholder="text('留空即可独立开始')"
        @change="selectSources"
      >
        <el-option v-for="task in sources" :key="task.key" :value="task.key" :label="task.title + ' · ' + task.key" />
      </el-select>
      <span class="help">{{ text("所选工作全部验收通过后才派发本项工作。默认使用每项工作的第一份成果。") }}</span>
    </el-form-item>
    <execution-picker
      :key="index"
      node
      :actor="node.assignee || ''"
      :resources="resources"
      :default-label="defaultLabel"
      :model-value="node.execution"
      @update:model-value="update(nodeExecution(node, $event, resources))"
    />
    <el-form-item v-if="!node.workflow && !node.effectKey" :label="text('退回后允许自动修改几次')">
      <el-input-number
        :model-value="node.automaticReworkLimit ?? 0"
        :min="0"
        :max="10"
        :step="1"
        step-strictly
        @change="update({ automaticReworkLimit: $event ?? 0 })"
      />
      <span class="help">{{ text("仅自动执行时生效。填 0 由责任人处理，填 1 可让原助手按验收意见再改一次。") }}</span>
    </el-form-item>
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
    <summary>{{ text("高级编辑") }} · {{ text("工作图 JSON（tasks、changes）") }}</summary>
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
.help {
  width: 100%;
  color: var(--el-text-color-regular);
  margin-top: 5px;
  line-height: 1.5;
  font-size: 13px;
}
@media (max-width: 540px) {
  .participants {
    grid-template-columns: 1fr;
    gap: 0;
  }
}
</style>

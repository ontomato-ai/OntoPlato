<script setup lang="ts">
import { computed, ref, watch } from "vue";
import { ElSelect, ElOption, ElFormItem, ElAlert } from "element-plus";
import {
  executionLabel,
  protocols,
  resourceFor,
  resourceTitle,
  type Protocol,
  type Execution,
  type Resource,
} from "./execution";
import { text } from "./text";

const props = defineProps<{
  resources: Resource[];
  actor: string;
  node?: boolean;
  defaultLabel?: string;
  modelValue?: Execution;
}>();
const emit = defineEmits<{ "update:modelValue": [value: Execution | undefined] }>();
const kinds = Object.keys(protocols) as Protocol[];
const kind = ref<Protocol | "manual" | "member" | "">("");
const selected = computed(() => resourceFor(props.resources, props.modelValue));
const instance = ref("");
const eligible = computed(() =>
  props.resources.filter((r) => r.protocol === kind.value && (!r.actor || r.actor === props.actor)),
);
const instances = computed(() => {
  if (kind.value !== "gateway" && kind.value !== "hermes") return [];
  return [...new Map(eligible.value.map((item) => [item.adapter, item.adapterLabel ?? item.adapter])).entries()];
});
const available = computed(() =>
  instances.value.length < 2 ? eligible.value : eligible.value.filter((r) => r.adapter === instance.value),
);
const active = computed(() => available.value.findIndex((r) => r === selected.value));
watch(
  () => [props.modelValue, props.actor, props.resources],
  () => {
    const choice = props.modelValue;
    if (!choice) kind.value = props.node ? "member" : "manual";
    else if ("mode" in choice) kind.value = "manual";
    else if (choice.adapter) {
      kind.value = selected.value?.protocol ?? "";
      instance.value = choice.adapter;
    }
  },
  { immediate: true },
);
function chooseKind(value: typeof kind.value) {
  kind.value = value;
  instance.value = "";
  if (value === "manual") emit("update:modelValue", { mode: "manual" });
  else if (value === "member") emit("update:modelValue", undefined);
  else emit("update:modelValue", { adapter: "", agentRef: "" });
}
function chooseInstance(value: string) {
  instance.value = value;
  emit("update:modelValue", { adapter: "", agentRef: "" });
}
function chooseResource(index: number) {
  const { adapter, agentRef } = available.value[index];
  emit("update:modelValue", { adapter, agentRef });
}
</script>
<template>
  <el-form-item :label="text(node ? '节点执行方式' : '默认执行方式')">
    <el-select :model-value="kind" @change="chooseKind">
      <el-option v-if="node" value="member" :label="[text('沿用成员设置'), defaultLabel].filter(Boolean).join(' · ')" />
      <el-option value="manual" :label="text('真人办理')" />
      <el-option
        v-for="key in kinds.filter((k) => node || k !== 'praxis')"
        :key="key"
        :value="key"
        :label="text(protocols[key])"
      />
    </el-select>
    <small v-if="kind === 'manual'">{{ text("由本人提交。获授权的成员可以先请助手起草。") }}</small>
    <small v-else-if="kind === 'member'">{{ text("派发时采用责任人的默认方式。此处可以单独改选。") }}</small>
    <small v-else-if="kind === 'praxis'">{{ text("工作流完成审批后，审批回执还要交给项目验收人。") }}</small>
    <small v-else-if="kind">{{ text("派发后自动办理并提交成果，责任仍由所选成员承担。") }}</small>
  </el-form-item>
  <el-form-item v-if="instances.length > 1" :label="text('执行适配器')">
    <el-select :model-value="instance" filterable @change="chooseInstance">
      <el-option v-for="[id, label] in instances" :key="id" :value="id" :label="label" />
    </el-select>
  </el-form-item>
  <el-form-item
    v-if="kind && kind !== 'manual' && kind !== 'member' && (instances.length < 2 || instance)"
    :label="text(protocols[kind])"
  >
    <el-select
      :model-value="active < 0 ? undefined : active"
      filterable
      :no-data-text="text('当前没有可选记录')"
      @change="chooseResource"
    >
      <el-option v-for="(item, index) in available" :key="index" :value="index" :label="resourceTitle(item)" />
    </el-select>
    <small v-if="active >= 0">{{ selected?.description }}</small>
    <small v-if="!available.length">{{ text("此成员暂无可用资源，请联系域管理员检查执行适配器和项目授权。") }}</small>
  </el-form-item>
  <el-alert
    v-if="modelValue && 'adapter' in modelValue && modelValue.adapter && active < 0"
    type="warning"
    :closable="false"
    :title="executionLabel(resources, modelValue) + ' · ' + text('请选择可用的执行资源')"
  />
</template>

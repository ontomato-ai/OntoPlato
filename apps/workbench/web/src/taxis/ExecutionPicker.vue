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
const available = computed(() =>
  props.resources.filter((r) => r.protocol === kind.value && (!r.actor || r.actor === props.actor)),
);
const active = computed(() => available.value.findIndex((r) => r === selected.value));
watch(
  () => [props.modelValue, props.actor, props.resources],
  () => {
    const choice = props.modelValue;
    if (!choice) kind.value = props.node ? "member" : "manual";
    else if ("mode" in choice) kind.value = "manual";
    else if (choice.adapter) kind.value = selected.value?.protocol ?? "";
  },
  { immediate: true },
);
function chooseKind(value: typeof kind.value) {
  kind.value = value;
  if (value === "manual") emit("update:modelValue", { mode: "manual" });
  else if (value === "member") emit("update:modelValue", undefined);
  else emit("update:modelValue", { adapter: "", agentRef: "" });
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
  </el-form-item>
  <el-form-item v-if="kind && kind !== 'manual' && kind !== 'member'" :label="text(protocols[kind])">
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

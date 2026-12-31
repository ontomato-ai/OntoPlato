<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref } from "vue";
import { ElAlert, ElFormItem, ElInput, ElSelect, ElOption } from "element-plus";
import { apiPost } from "@ontomato/platform-core/utils/api";
import type { Row } from "./projects";
import { translated } from "./presentation";
import { text } from "./text";

type Output = {
  item: string;
  rework?: string;
  previous?: string;
  revision?: number;
  content_ref?: string;
  digest?: string;
};
type Material = {
  title?: string;
  slot: string;
  content?: string;
  content_ref?: string;
  digest?: string;
  revision_no?: number;
  evidence_key?: string;
  source_version?: number;
  verdict?: string;
};
type Preview = { title: string; criteria?: string; revision: number; outputs: Output[]; inputs: Material[] };
const props = defineProps<{ project: Row; assignment: Row; checked: boolean; previewOnly?: boolean }>();
const emit = defineEmits<{ edit: [item: string, content: string]; dirty: [value: boolean] }>();
const preview = ref<Preview>();
const item = ref("");
const edits = ref<Record<string, string>>({});
const problem = ref("");
const controller = new AbortController();
const output = computed(() => preview.value?.outputs.find((row) => row.item === item.value));
function choose(key: string) {
  item.value = key;
  emit("edit", key, edits.value[key]);
}
function update(value: string) {
  edits.value[item.value] = value;
  emit("edit", item.value, value);
  emit("dirty", true);
}
onMounted(async () => {
  const { signal } = controller;
  try {
    const value: Preview = await apiPost(
      "/taxis/executors",
      {
        purpose: "delivery",
        projectId: props.project.id,
        assignmentId: props.assignment.id,
        round: Number(props.assignment.round),
      },
      { signal },
    );
    if (signal.aborted) return;
    if (value.revision !== Number(props.project.rev)) {
      problem.value = text("项目已更新，请刷新后重新办理。");
      return;
    }
    preview.value = value;
    edits.value = Object.fromEntries(value.outputs.map((o) => [o.item, o.previous ?? ""]));
    if (props.previewOnly) return;
    if (value.outputs.length) choose(value.outputs[0].item);
    else problem.value = text("当前没有待提交的成果项。");
  } catch {
    if (!signal.aborted) problem.value = text("无法读取办理材料，请刷新并确认你仍是这轮工作的责任人。");
  }
});
onBeforeUnmount(() => controller.abort());
</script>

<template>
  <el-alert v-if="problem" type="warning" :closable="false" :title="problem" />
  <section v-else-if="preview" class="materials">
    <template v-if="!previewOnly">
      <strong>{{ preview.title }}</strong>
      <p>{{ text("验收标准") }} · {{ preview.criteria || text("未单独填写，请与验收人确认交付要求。") }}</p>
    </template>
    <article v-for="input in preview.inputs" :key="input.slot">
      <strong
        >{{ text("上游材料") }} · {{ input.title || input.evidence_key || input.slot }} · {{ text("版本") }}
        {{ input.revision_no || input.source_version }}</strong
      >
      <p v-if="input.content">{{ input.content }}</p>
      <p v-else-if="input.content_ref">
        {{ text("外部引用") }} · {{ input.content_ref }}<br />{{ text("内容摘要值") }} · {{ input.digest }}
      </p>
      <p v-else-if="input.verdict">{{ translated("verdict", input.verdict) }}</p>
    </article>
    <template v-if="output && !previewOnly">
      <el-form-item v-if="preview.outputs.length > 1 || output.item !== 'result'" :label="text('成果项')" required>
        <el-select :model-value="item" @change="choose">
          <el-option
            v-for="o in preview.outputs"
            :key="o.item"
            :label="o.item === 'result' ? text('默认成果') : o.item"
            :value="o.item"
          />
        </el-select>
      </el-form-item>
      <article v-if="output.rework" class="rework">
        <strong>{{ text("退回意见") }} · {{ text("版本") }} {{ output.revision }}</strong>
        <p>{{ output.rework }}</p>
        <details v-if="output.previous">
          <summary>{{ text("查看上次原稿") }}</summary>
          <p>{{ output.previous }}</p>
        </details>
        <p v-else-if="output.content_ref">
          {{ text("外部引用") }} · {{ output.content_ref }}<br />{{ text("内容摘要值") }} · {{ output.digest }}
        </p>
      </article>
      <el-form-item
        :label="text(output.rework ? '修改后重新提交的正文' : '成果正文')"
        required
        :error="checked && !edits[item]?.trim() ? text('请填写此项') : undefined"
      >
        <el-input
          type="textarea"
          :rows="7"
          :model-value="edits[item]"
          :placeholder="text('写下本次交付的结果和依据，验收人将看到这段正文')"
          @update:model-value="update"
        />
      </el-form-item>
    </template>
  </section>
  <p v-else role="status">{{ text("正在读取办理材料…") }}</p>
</template>
<style scoped>
.materials {
  line-height: 1.6;
  overflow-wrap: anywhere;
}
article {
  background: var(--el-fill-color-light);
  border-radius: 8px;
  padding: 12px;
}
article,
.materials > p {
  margin: 6px 0 16px;
}
article p {
  white-space: pre-wrap;
  margin: 6px 0;
}
.rework {
  background: var(--el-color-warning-light-9);
  border-inline-start: 3px solid var(--el-color-warning);
}
summary {
  cursor: pointer;
  color: var(--el-color-primary);
}
</style>

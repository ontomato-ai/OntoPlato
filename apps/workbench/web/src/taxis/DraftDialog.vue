<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from "vue";
import {
  ElAlert,
  ElButton,
  ElCheckbox,
  ElCheckboxGroup,
  ElDialog,
  ElForm,
  ElFormItem,
  ElInput,
  ElOption,
  ElSelect,
} from "element-plus";
import { apiPost } from "@ontomato/platform-core/utils/api";
import { commandSender, type Row } from "./projects";
import { text } from "./text";

type Assistant = { adapter: string; agentRef: string; label: string; description: string };
type Preview = {
  revision: number;
  title: string;
  criteria?: string;
  outputs: { item: string; rework?: string }[];
  inputs: { slot: string; content: string }[];
  resources: Assistant[];
  drafts: { id: string; item: string; adapter: string; agentRef: string; status: string; content?: string }[];
};

const props = defineProps<{ project: Row; assignment: Row; actions: Record<string, string> }>();
const emit = defineEmits<{ close: [saved: boolean] }>();
const preview = ref<Preview>();
const item = ref("");
const assistantIndex = ref(0);
const instruction = ref("");
const slots = ref<string[]>([]);
const body = ref("");
const saving = ref(false);
const error = ref("");
const send = commandSender();
const controller = new AbortController();
let timer: ReturnType<typeof setTimeout> | undefined;
const output = computed(() => preview.value?.outputs.find((o) => o.item === item.value));
const draft = computed(() => preview.value?.drafts.find((d) => d.item === item.value));
const ready = computed(() => draft.value?.status === "succeeded");
const pending = computed(() => ["queued", "running"].includes(draft.value?.status ?? ""));
const assistant = computed(() => preview.value?.resources[assistantIndex.value]);
const edited = computed(() => ready.value && body.value !== draft.value?.content);

watch([item, draft], () => {
  body.value = draft.value?.content ?? "";
  instruction.value = "";
  slots.value = [];
  const match = preview.value?.resources.findIndex(
    (r) => r.adapter === draft.value?.adapter && r.agentRef === draft.value.agentRef,
  );
  assistantIndex.value = match !== undefined && match >= 0 ? match : 0;
  clearTimeout(timer);
  if (pending.value) timer = setTimeout(load, 2500);
});

async function load() {
  error.value = "";
  try {
    const value: Preview = await apiPost(
      "/taxis/executors",
      {
        purpose: "draft",
        projectId: props.project.id,
        assignmentId: props.assignment.id,
        round: Number(props.assignment.round),
      },
      { signal: controller.signal },
    );
    if (controller.signal.aborted) return;
    preview.value = value;
    if (!value.outputs.some((o) => o.item === item.value)) item.value = value.outputs[0]?.item ?? "";
  } catch {
    preview.value = undefined;
    error.value = text("仅支持本人已接收且仍可提交的人工工作。请核对项目权限和委派状态。");
  }
}

async function save(confirm: boolean) {
  if (saving.value || pending.value || !preview.value || !assistant.value || !output.value) return;
  saving.value = true;
  error.value = "";
  const form = { assignmentId: props.assignment.id, "round:number": String(props.assignment.round), item: item.value };
  const project = { ...props.project, rev: preview.value.revision };
  try {
    if (confirm) {
      if (!ready.value || !draft.value || !body.value.trim()) return;
      await send(
        props.actions.SubmitDeliverable,
        "SubmitDeliverable",
        {
          ...form,
          content: body.value,
          draftId: draft.value.id,
        },
        project,
      );
      emit("close", true);
    } else {
      const { adapter, agentRef } = assistant.value;
      const context = {
        title: preview.value.title,
        criteria: preview.value.criteria,
        ...output.value,
        inputs: preview.value.inputs.filter((i) => slots.value.includes(i.slot)),
        instruction: instruction.value.trim() || undefined,
      };
      if (JSON.stringify(context).length > 64000) throw Error(text("材料过长，请减少勾选的内容。"));
      await send(
        props.actions.RequestDraft,
        "RequestDraft",
        {
          ...form,
          adapter,
          agentRef,
          "slots:json": JSON.stringify(slots.value),
          ...(context.instruction ? { instruction: context.instruction } : {}),
        },
        project,
      );
      await load();
    }
  } catch (cause) {
    error.value = cause instanceof Error ? cause.message : text("加载失败，请重试");
  } finally {
    saving.value = false;
  }
}

onMounted(load);
onBeforeUnmount(() => {
  controller.abort();
  clearTimeout(timer);
});
</script>

<template>
  <el-dialog
    :model-value="true"
    :title="text('请助手起草')"
    width="min(620px, 94%)"
    :show-close="!saving"
    :close-on-click-modal="false"
    :close-on-press-escape="!saving && !edited"
    @close="emit('close', false)"
  >
    <el-alert v-if="error" type="error" :closable="false" :title="error" />
    <template v-if="preview">
      <strong>{{ preview.title }} · {{ text("轮次") }} {{ assignment.round }}</strong>
      <p v-if="!preview.outputs.length">{{ text("当前没有待提交的成果项。") }}</p>
      <p v-else-if="!preview.resources.length">
        {{ text("没有可用助手。可直接提交成果，或请管理员为本项目登记你的智能体。") }}
      </p>
      <el-form v-else label-position="top" :disabled="saving" @submit.prevent>
        <el-form-item :label="text('成果项')">
          <el-select v-model="item" :disabled="edited || pending || preview.outputs.length === 1">
            <el-option
              v-for="o in preview.outputs"
              :key="o.item"
              :label="o.item === 'result' ? text('默认成果') : o.item"
              :value="o.item"
            />
          </el-select>
        </el-form-item>
        <p v-if="preview.criteria">{{ text("验收标准") }} · {{ preview.criteria }}</p>
        <p v-if="output?.rework">{{ text("退回意见") }} · {{ output.rework }}</p>
        <el-form-item :label="text('我的平台助手')">
          <el-select v-model="assistantIndex" :disabled="pending || ready">
            <el-option v-for="(r, index) in preview.resources" :key="index" :label="r.label" :value="index" />
          </el-select>
          <span v-if="assistant?.description">{{ assistant.description }}</span>
        </el-form-item>
        <template v-if="ready">
          <p>{{ text("请核对并修改正文。确认后以你的名义提交给验收人。") }}</p>
          <el-form-item :label="text('成果正文')" required>
            <el-input v-model="body" type="textarea" :rows="10" maxlength="64000" />
          </el-form-item>
          <p v-if="edited">{{ text("关闭将丢弃本次编辑，保留助手原稿。") }}</p>
        </template>
        <el-alert
          v-else-if="pending"
          :title="text('正在起草')"
          type="info"
          :closable="false"
          :description="text('可关闭窗口，稍后从这条委派查看草稿。')"
        />
        <template v-else>
          <el-alert v-if="draft" :title="text('起草未完成')" type="warning" :closable="false" />
          <p>
            {{
              text(
                "将在本域以你的身份调用所选 OntoPlato 助手。发送工作标题、成果项、验收标准、退回意见、起草要求和勾选的材料。",
              )
            }}
          </p>
          <el-form-item v-if="preview.inputs.length" :label="text('随附材料')">
            <el-checkbox-group v-model="slots">
              <div v-for="input in preview.inputs" :key="input.slot">
                <el-checkbox :value="input.slot">{{ input.slot }}</el-checkbox>
                <pre>{{ input.content }}</pre>
              </div>
            </el-checkbox-group>
          </el-form-item>
          <el-form-item :label="text('起草要求')">
            <el-input v-model="instruction" type="textarea" :rows="3" maxlength="2000" />
          </el-form-item>
        </template>
      </el-form>
    </template>
    <template #footer>
      <el-button :disabled="saving" @click="emit('close', false)">{{ text("取消") }}</el-button>
      <el-button v-if="!preview && error" type="primary" @click="load">{{ text("刷新") }}</el-button>
      <el-button
        v-if="assistant && output && !pending"
        :loading="saving"
        type="primary"
        :disabled="ready && !body.trim()"
        @click="save(ready)"
        >{{ text(ready ? "确认提交" : "生成草稿") }}</el-button
      >
    </template>
  </el-dialog>
</template>

<style scoped>
strong,
p,
pre {
  overflow-wrap: anywhere;
  white-space: pre-wrap;
}
pre {
  font: inherit;
  font-size: var(--el-font-size-base);
  line-height: 1.6;
  max-height: 10rem;
  overflow: auto;
  margin: 0 0 12px;
  padding: 10px;
  background: var(--el-fill-color-light);
}
</style>

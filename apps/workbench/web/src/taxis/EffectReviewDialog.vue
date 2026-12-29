<script setup lang="ts">
import { ref } from "vue";
import { ElAlert, ElButton, ElDialog, ElForm, ElFormItem, ElInput, ElRadio, ElRadioGroup } from "element-plus";
import { commandSender, type Row } from "./projects";
import { text } from "./text";

const props = defineProps<{ row: Row; project: Row; action: string; retry: boolean }>();
const emit = defineEmits<{ close: []; saved: [projectId: string] }>();
const outcome = ref("");
const evidence = ref("");
const notes = ref("");
const saving = ref(false);
const error = ref("");
const send = commandSender();

async function save() {
  if (saving.value) return;
  saving.value = true;
  error.value = "";
  try {
    const payload: Record<string, string | boolean> = props.retry
      ? { executionId: String(props.row.execution_id), reason: notes.value, confirmedNoEffect: true }
      : { issueId: props.row.id, resolution: notes.value, outcome: outcome.value, evidenceRef: evidence.value };
    const id = await send(props.action, props.retry ? "RetryExecution" : "ResolveIssue", payload, props.project);
    emit("saved", id);
  } catch (cause) {
    error.value = cause instanceof Error ? cause.message : text("加载失败，请重试");
  } finally {
    saving.value = false;
  }
}
</script>

<template>
  <el-dialog
    :model-value="true"
    :title="text(retry ? '授权重试' : '核实结果')"
    width="min(510px, 94%)"
    :show-close="!saving"
    :close-on-click-modal="false"
    :close-on-press-escape="!saving"
    @close="emit('close')"
  >
    <strong>{{ row.title }} · {{ row.effect_key }} · {{ text("轮次") }} {{ row.round }}</strong>
    <p>{{ text(retry ? "确认后将按原委派重新执行一次。" : "仅登记核实结论。重试需单独授权。") }}</p>
    <el-form label-position="top" :disabled="saving" @submit.prevent>
      <template v-if="retry">
        <p>{{ text("凭据编号") }} · {{ row.evidence_ref }}</p>
        <p>{{ text("核实说明") }} · {{ row.resolution }}</p>
      </template>
      <template v-else>
        <el-form-item :label="text('核实结论')" required>
          <el-radio-group v-model="outcome">
            <el-radio value="occurred">{{ text("已发生，仅补登记原凭据") }}</el-radio>
            <el-radio value="not_occurred">{{ text("未发生，且原请求已失效") }}</el-radio>
          </el-radio-group>
        </el-form-item>
        <el-form-item :label="text('凭据编号')" required>
          <el-input v-model="evidence" maxlength="128" :placeholder="text('请输入业务系统中可复核的回执或查询记录编号')" />
        </el-form-item>
      </template>
      <el-form-item :label="text(retry ? '重试原因' : '核实说明')" required>
        <el-input v-model="notes" type="textarea" :rows="3" maxlength="2000" />
      </el-form-item>
    </el-form>
    <el-alert v-if="error" type="error" :title="error" :closable="false" />
    <template #footer>
      <el-button :disabled="saving" @click="emit('close')">{{ text(retry ? "取消" : "继续核实") }}</el-button>
      <el-button type="primary" :loading="saving" :disabled="!notes.trim() || (!retry && (!outcome || !evidence.trim()))" @click="save">
        {{ text(retry ? "授权重试" : "登记核实结果") }}
      </el-button>
    </template>
  </el-dialog>
</template>

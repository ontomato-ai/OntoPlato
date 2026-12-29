<script setup lang="ts">
import { ref } from "vue";
import { ElAlert, ElButton, ElDialog, ElForm, ElFormItem, ElInput, ElOption, ElSelect, ElSwitch } from "element-plus";
import { manage, type Connection } from "./execution";
import { text } from "./text";

const props = defineProps<{ connection?: Connection }>();
const emit = defineEmits<{ close: []; saved: [adapter: string] }>();
const editing = props.connection;
const protocol = ref(editing?.protocol ?? "hermes");
const label = ref(editing?.label ?? "");
const url = ref(editing?.url ?? "");
const token = ref("");
const healthPath = ref(editing?.healthPath ?? "");
const enabled = ref(editing?.enabled ?? true);
const saving = ref(false);
const error = ref("");
async function save() {
  if (saving.value) return;
  if (!label.value.trim() || (!editing && (!url.value.trim() || !token.value.trim()))) {
    error.value = text("请填写所有必填项");
    return;
  }
  if (!editing) {
    try {
      const endpoint = new URL(url.value);
      if (endpoint.protocol !== "https:" || endpoint.username || endpoint.password || endpoint.search || endpoint.hash)
        throw Error();
    } catch {
      error.value = text("请填写 HTTPS 服务地址，凭据在单独的字段中填写。");
      return;
    }
  }
  saving.value = true;
  try {
    const params = editing
      ? { op: "updateAdapter", adapter: editing.adapter, revision: editing.revision, enabled: enabled.value }
      : {
          op: "createAdapter",
          protocol: protocol.value,
          url: url.value.trim(),
          healthPath: protocol.value === "gateway" ? healthPath.value.trim() || undefined : undefined,
        };
    const saved = await manage<{ adapter: string }>({
      ...params,
      label: label.value.trim(),
      token: token.value.trim() || undefined,
    });
    token.value = "";
    emit("saved", saved.adapter);
  } catch {
    error.value = text("保存失败，请核对同类型名称、服务地址和版本。");
  } finally {
    saving.value = false;
  }
}
</script>
<template>
  <el-dialog
    :model-value="true"
    :title="text(editing ? '编辑适配器' : '新增适配器')"
    width="min(520px,94%)"
    :show-close="!saving"
    :close-on-click-modal="false"
    :close-on-press-escape="!saving"
    @close="emit('close')"
  >
    <el-form label-position="top" :disabled="saving" @submit.prevent="save">
      <el-form-item :label="text('类型')" required>
        <el-select v-model="protocol" :disabled="!!editing">
          <el-option value="hermes" label="Hermes" />
          <el-option value="gateway" :label="text('外部网关')" />
        </el-select>
      </el-form-item>
      <el-form-item :label="text('名称')" required><el-input v-model="label" maxlength="128" /></el-form-item>
      <el-form-item :label="text('服务地址')" required>
        <el-input v-model="url" :disabled="!!editing" maxlength="2048" placeholder="https://..." />
      </el-form-item>
      <el-form-item v-if="protocol === 'gateway'" :label="text('健康检查路径（可选）')">
        <el-input v-model="healthPath" placeholder="/health" :disabled="!!editing" />
      </el-form-item>
      <el-form-item :label="text('访问令牌')" :required="!editing">
        <el-input
          v-model="token"
          type="password"
          autocomplete="new-password"
          :placeholder="editing ? text('留空沿用原凭据') : ''"
        />
      </el-form-item>
      <el-form-item v-if="editing" :label="text('启用')"><el-switch v-model="enabled" /></el-form-item>
      <el-alert v-if="error" :title="error" type="error" :closable="false" />
    </el-form>
    <template #footer>
      <el-button :disabled="saving" @click="emit('close')">{{ text("取消") }}</el-button>
      <el-button type="primary" :loading="saving" @click="save">{{ text("确认") }}</el-button>
    </template>
  </el-dialog>
</template>

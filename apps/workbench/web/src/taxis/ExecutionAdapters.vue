<script setup lang="ts">
import { computed, onMounted, onBeforeUnmount, ref } from "vue";
import {
  ElAlert,
  ElButton,
  ElDialog,
  ElEmpty,
  ElForm,
  ElFormItem,
  ElInput,
  ElOption,
  ElSelect,
  ElSwitch,
  ElTable,
  ElTableColumn,
  ElTag,
} from "element-plus";
import { randomId } from "@ontomato/contracts/random-id";
import AdapterForm from "./AdapterForm.vue";
import {
  adapterName,
  discoverResources,
  approvalOptions,
  manage,
  protocols,
  type Discovery,
  type Inventory,
  type ManagedResource,
} from "./execution";
import { text } from "./text";
import { directory, resolveMembers } from "./projects";

const inventory = ref<Inventory>();
const adapter = ref("");
const connection = computed(() => inventory.value?.connections.find((item) => item.adapter === adapter.value));
const resources = computed(() =>
  inventory.value?.resources.filter((item) =>
    connection.value?.builtin ? item.protocol === connection.value.protocol : item.adapter === adapter.value,
  ),
);
const dialogMode = ref<"new" | "edit">();
async function adapterSaved(id: string) {
  dialogMode.value = undefined;
  adapter.value = id;
  await refresh();
}
const candidates = ref<{ id: string; name: string }[]>([]);
let lookup: AbortController | undefined;
const searching = ref(false);
async function searchMembers(keyword: string) {
  lookup?.abort();
  const request = new AbortController();
  lookup = request;
  searching.value = true;
  try {
    const users = await directory({ kind: "member", keyword, limit: 50 }, request.signal);
    if (!request.signal.aborted)
      candidates.value = users.map(({ id, name }) => ({
        id,
        name: users.some((other) => other.id !== id && other.name === name) ? name + " · " + id.slice(-6) : name,
      }));
  } catch {
    if (!request.signal.aborted) formError.value = text("成员加载失败，请重试");
  } finally {
    if (!request.signal.aborted) searching.value = false;
  }
}
function resourceKey(row: ManagedResource) {
  return JSON.stringify([row.adapter, row.agentRef]);
}
const projects = computed(
  () =>
    inventory.value?.projects.filter(
      (item) => !connection.value?.projectIds || connection.value.projectIds.includes(item.id),
    ) ?? [],
);
const protocol = computed(() => connection.value?.protocol);
const native = computed(() => protocol.value === "ontoplato" || protocol.value === "praxis");
const discovery = ref<Discovery[]>([]);
const approvals = ref<{ id: string; name: string }[]>([]);
const readingNodes = ref(false);
const form = ref<ReturnType<typeof defaults>>();
const loading = ref(false);
const inspecting = ref(false);
const saving = ref(false);
const error = ref("");
const notice = ref("");
const formError = ref("");
const principals = ref(new Map<string, string>());
const controller = new AbortController();
onBeforeUnmount(() => {
  controller.abort();
  lookup?.abort();
});
function reset() {
  discovery.value = [];
  notice.value = "";
  error.value = "";
}
async function refresh() {
  loading.value = true;
  reset();
  try {
    inventory.value = await manage<Inventory>({ op: "list" });
    if (!connection.value) adapter.value = inventory.value.connections[0]?.adapter ?? "";
    const members = inventory.value.resources
      .filter((r) => r.actor)
      .map((r) => ({ id: r.agentRef, actor_id: r.actor! }));
    principals.value = await resolveMembers({ members }, controller.signal).catch(() => new Map<string, string>());
  } catch {
    inventory.value = undefined;
    error.value = text("无法加载适配器，请检查域配置和管理权限。");
  } finally {
    loading.value = false;
  }
}
async function inspect() {
  inspecting.value = true;
  reset();
  try {
    const options = await discoverResources(connection.value!);
    discovery.value = options ?? [];
    if (native.value) notice.value = text("发现可选资源") + " · " + discovery.value.length;
    else notice.value = options ? text("连接检查通过") : text("此网关未配置健康检查路径");
  } catch {
    error.value = text("检查失败，请核对服务、凭据和资源权限。");
  } finally {
    inspecting.value = false;
  }
}
function defaults(row?: ManagedResource) {
  return {
    editing: !!row,
    adapter: row?.adapter ?? adapter.value,
    executionActor: row?.actor ?? "",
    revision: row?.revision ?? 0,
    agentRef: row?.agentRef ?? (protocol.value === "gateway" ? "" : randomId()),
    enabled: row?.enabled ?? true,
    projectIds: row ? (row.projectIds ?? projects.value.map((p) => p.id)).slice() : [],
    label: row?.label ?? "",
    description: row?.description ?? "",
    index: undefined as number | undefined,
    instructions: "",
    model: "",
    targetClass: "",
    decisionNode: "",
  };
}
async function open(row?: ManagedResource) {
  formError.value = "";
  approvals.value = [];
  if (!row && native.value && !discovery.value.length) {
    await inspect();
    if (!discovery.value.length) return;
  }
  form.value = defaults(row);
  if (!row && native.value) {
    candidates.value = [];
    void searchMembers("");
  }
}
async function select(index: number) {
  if (!form.value) return;
  const item = discovery.value[index];
  form.value.index = index;
  form.value.label = item.name;
  form.value.description = item.description?.slice(0, 1000) ?? "";
  if ("workflowId" in item.ref) {
    form.value.decisionNode = "";
    formError.value = "";
    approvals.value = [];
    readingNodes.value = true;
    try {
      approvals.value = await approvalOptions(item.ref);
      if (!approvals.value.length) formError.value = text("此工作流没有可用的人工审批节点");
    } catch {
      formError.value = text("检查失败，请核对服务、凭据和资源权限。");
    } finally {
      readingNodes.value = false;
    }
  }
}
async function save() {
  const data = form.value;
  if (!data || saving.value) return;
  formError.value = "";
  let definition;
  if (!data.editing) {
    if (native.value && data.index !== undefined) {
      definition = discovery.value[data.index]?.ref;
      if (protocol.value === "praxis")
        definition = { ...definition, targetClass: data.targetClass, decisionNode: data.decisionNode };
    }
    if (protocol.value === "hermes")
      definition = { instructions: data.instructions, model: data.model.trim() || undefined };
  }
  if (
    !data.label.trim() ||
    (native.value && !data.executionActor) ||
    !data.agentRef.trim() ||
    (data.enabled && !data.projectIds.length) ||
    (!data.editing &&
      ((native.value && !definition) ||
        (protocol.value === "hermes" && !data.instructions.trim()) ||
        (protocol.value === "praxis" && (!data.targetClass.trim() || !data.decisionNode.trim()))))
  ) {
    formError.value = text("请填写所有必填项");
    return;
  }
  saving.value = true;
  try {
    await manage({
      op: "save",
      adapter: data.adapter,
      executionActor: connection.value?.builtin && data.adapter === adapter.value ? data.executionActor : undefined,
      agentRef: data.agentRef,
      label: data.label,
      description: data.description,
      enabled: data.enabled,
      projectIds: data.projectIds,
      revision: data.revision,
      definition,
    });
    form.value = undefined;
    await refresh();
  } catch {
    formError.value = text("保存失败，请核对资源和项目授权，刷新后重试。");
  } finally {
    saving.value = false;
  }
}
function scope(row: ManagedResource) {
  if (!row.projectIds) return text("服务器默认范围");
  return (
    projects.value
      .filter((p) => row.projectIds?.includes(p.id))
      .map((p) => p.title)
      .join("、") || "—"
  );
}
onMounted(refresh);
</script>
<template>
  <main class="adapters" :aria-busy="loading">
    <header>
      <h1>{{ text("执行适配器") }}</h1>
      <el-button :loading="loading" :disabled="inspecting || saving" @click="refresh">{{ text("刷新") }}</el-button>
      <el-button
        v-if="inventory"
        type="primary"
        :disabled="loading || inspecting || saving"
        @click="dialogMode = 'new'"
        >{{ text("新增适配器") }}</el-button
      >
    </header>
    <el-alert v-if="error" type="error" :closable="false" :title="error" />
    <adapter-form
      v-if="dialogMode"
      :connection="dialogMode === 'edit' ? connection : undefined"
      @saved="adapterSaved"
      @close="dialogMode = undefined"
    />
    <el-empty v-if="inventory && !connection" :description="text('暂无适配器，请检查 Taxis 服务版本。')" />
    <div v-if="connection && protocol" class="workspace">
      <nav :aria-label="text('执行适配器')">
        <button
          v-for="item in inventory?.connections"
          :key="item.adapter"
          type="button"
          :aria-pressed="adapter === item.adapter"
          :disabled="loading || inspecting || saving"
          @click="
            adapter = item.adapter;
            reset();
          "
        >
          <strong>{{ adapterName(item) }}</strong>
          <small
            >{{ item.builtin ? text("平台内置") : item.protocol === "hermes" ? "Hermes" : text("外部网关")
            }}<template v-if="item.enabled === false"> · {{ text("已停用") }}</template></small
          >
        </button>
      </nav>
      <section>
        <div class="toolbar">
          <h2>{{ adapterName(connection) }}</h2>
          <el-button v-if="connection.managed" :disabled="loading || inspecting" @click="dialogMode = 'edit'">{{
            text("编辑适配器")
          }}</el-button>
          <el-button :loading="inspecting" :disabled="loading || connection.enabled === false" @click="inspect">{{
            text(native ? "检查并发现资源" : "检查连接")
          }}</el-button>
          <el-button type="primary" :disabled="inspecting || loading || connection.enabled === false" @click="open()">{{
            text("登记资源")
          }}</el-button>
        </div>
        <p v-if="native">{{ text("按当前账号发现资源，登记时会校验执行成员的访问权限。") }}</p>
        <p v-else-if="connection.url">{{ connection.url }}</p>
        <p v-else>{{ text("连接由服务端预置") }}</p>
        <el-alert v-if="notice" type="info" :closable="false" :title="notice" />
        <el-table :data="resources" :row-key="resourceKey" :empty-text="text('此连接尚无已登记资源')">
          <el-table-column :label="text('名称')" min-width="190">
            <template #default="{ row }">
              <strong>{{ row.label }}</strong>
              <span v-if="row.workflow"> · v{{ row.workflow.version }}</span>
              <small v-if="row.model">{{ row.model }}</small>
              <small v-if="row.workflow">{{ row.workflow.targetClass }} · {{ row.workflow.decisionNode }}</small>
            </template>
          </el-table-column>
          <el-table-column v-if="native" :label="text('执行身份')" min-width="130">
            <template #default="{ row }">{{ principals.get(row.actor) ?? text("成员不可用") }}</template>
          </el-table-column>
          <el-table-column prop="description" :label="text('能力说明')" min-width="180" />
          <el-table-column :label="text('授权项目')" min-width="180"
            ><template #default="{ row }">{{ scope(row) }}</template></el-table-column
          >
          <el-table-column :label="text('状态')" width="112">
            <template #default="{ row }"
              ><el-tag :type="row.enabled ? 'success' : 'info'">{{
                text(row.enabled ? "已启用" : "已停用")
              }}</el-tag></template
            >
          </el-table-column>
          <el-table-column width="128" fixed="right">
            <template #default="{ row }"
              ><el-button
                link
                type="primary"
                :disabled="inspecting || loading || connection.enabled === false"
                @click="open(row)"
                >{{ text("编辑授权") }}</el-button
              ></template
            >
          </el-table-column>
        </el-table>
      </section>
    </div>
    <el-dialog
      v-if="form && protocol"
      :model-value="true"
      :title="text(form.editing ? '编辑授权' : '登记资源')"
      width="min(540px,94%)"
      :close-on-click-modal="false"
      :show-close="!saving && !readingNodes"
      :close-on-press-escape="!saving && !readingNodes"
      @close="form = undefined"
    >
      <p v-if="connection">{{ adapterName(connection) }}</p>
      <el-form label-position="top" :disabled="saving || readingNodes" @submit.prevent="save">
        <el-form-item v-if="native" :label="text('执行身份')" required>
          <span v-if="form.editing">{{ principals.get(form.executionActor) ?? text("成员不可用") }}</span>
          <template v-else>
            <el-select
              v-model="form.executionActor"
              filterable
              remote
              :remote-method="searchMembers"
              :loading="searching"
              :placeholder="text('按姓名搜索')"
            >
              <el-option v-for="user in candidates" :key="user.id" :value="user.id" :label="user.name" />
            </el-select>
            <small>{{ text("选择授权项目中的成员，确认后由平台为其准备后台执行凭据。") }}</small>
          </template>
        </el-form-item>
        <template v-if="!form.editing">
          <el-form-item v-if="native" required :label="text(protocols[protocol])">
            <el-select :model-value="form.index" filterable @change="select">
              <el-option
                v-for="(option, i) in discovery"
                :key="i"
                :value="i"
                :label="
                  option.name + ('version' in option.ref ? ' · v' + option.ref.version : ' · ' + option.ref.providerId)
                "
              />
            </el-select>
          </el-form-item>
          <template v-if="protocol === 'praxis'">
            <el-form-item required :label="text('业务对象类型')"
              ><el-input v-model="form.targetClass" maxlength="128"
            /></el-form-item>
            <el-form-item required :label="text('人工审批节点')"
              ><el-select v-model="form.decisionNode" filterable :loading="readingNodes">
                <el-option v-for="node in approvals" :key="node.id" :value="node.id" :label="node.name" /> </el-select
            ></el-form-item>
          </template>
          <template v-else-if="protocol === 'hermes'">
            <el-form-item required :label="text('预设指令')"
              ><el-input v-model="form.instructions" type="textarea" :rows="3" maxlength="8000"
            /></el-form-item>
            <el-form-item :label="text('模型别名（可选）')"
              ><el-input v-model="form.model" maxlength="128"
            /></el-form-item>
          </template>
          <el-form-item v-else-if="protocol === 'gateway'" required :label="text('网关资源标识')"
            ><el-input v-model="form.agentRef" maxlength="128"
          /></el-form-item>
        </template>
        <el-form-item required :label="text('名称')"><el-input v-model="form.label" maxlength="128" /></el-form-item>
        <el-form-item :label="text('能力说明')"
          ><el-input v-model="form.description" type="textarea" maxlength="1000"
        /></el-form-item>
        <el-form-item :required="form.enabled" :label="text('授权项目')">
          <el-select v-model="form.projectIds" multiple filterable>
            <el-option
              v-for="project in projects"
              :key="project.id"
              :label="project.title + ' · ' + project.key"
              :value="project.id"
            />
          </el-select>
        </el-form-item>
        <el-form-item v-if="form.editing || !native" :label="text('启用')"
          ><el-switch v-model="form.enabled"
        /></el-form-item>
        <el-alert v-if="formError" :title="formError" type="error" :closable="false" />
      </el-form>
      <template #footer>
        <el-button :disabled="saving || readingNodes" @click="form = undefined">{{ text("取消") }}</el-button>
        <el-button type="primary" :loading="saving" :disabled="readingNodes" @click="save">{{
          text("确认")
        }}</el-button>
      </template>
    </el-dialog>
  </main>
</template>
<style scoped>
.adapters {
  height: 100%;
  overflow: auto;
  box-sizing: border-box;
  padding: var(--page-content-gap, 20px) var(--page-gutter, 24px);
  color: var(--el-text-color-primary);
}
header,
.toolbar {
  display: flex;
  align-items: center;
  gap: 12px;
  flex-wrap: wrap;
  margin-bottom: 18px;
}
h1 {
  font-size: 21px;
  font-weight: 600;
  margin: 0 auto 0 0;
}
.workspace {
  display: grid;
  grid-template-columns: minmax(190px, 240px) minmax(0, 1fr);
  gap: 24px;
}
nav {
  border-inline-end: 1px solid var(--el-border-color-lighter);
  padding-inline-end: 16px;
  display: flex;
  flex-direction: column;
  gap: 6px;
}
nav button {
  font: inherit;
  font-size: 14px;
  text-align: start;
  cursor: pointer;
  color: inherit;
  border: 0;
  background: transparent;
  border-radius: 7px;
  padding: 12px;
  overflow-wrap: anywhere;
}
nav button:hover {
  background: var(--el-fill-color-light);
}
nav button[aria-pressed="true"] {
  background: var(--el-color-primary-light-9);
  color: var(--el-color-primary);
}
nav small {
  margin-top: 4px;
}
section {
  min-width: 0;
}
h2 {
  font-size: 17px;
  margin: 0 auto 0 0;
}
@media (max-width: 760px) {
  .workspace {
    grid-template-columns: minmax(0, 1fr);
  }
  nav {
    flex-direction: row;
    overflow: auto;
    border: 0;
    padding: 0;
  }
  nav button {
    flex-shrink: 0;
  }
}
.el-alert {
  margin-block: 12px;
}
p,
small {
  font-size: 13px;
  color: var(--el-text-color-secondary);
}
small {
  display: block;
}
.el-button + .el-button {
  margin-inline-start: 0;
}
</style>

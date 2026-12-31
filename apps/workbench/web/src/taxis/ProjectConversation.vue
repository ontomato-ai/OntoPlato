<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref } from "vue";
import { ElAlert, ElButton, ElInput, ElOption, ElSelect } from "element-plus";
import { MessageSquare, Plus, Send, X } from "lucide-vue-next";
import { randomId } from "@ontomato/contracts/random-id";
import { apiPost } from "@ontomato/platform-core/utils/api";
import LifecycleCard from "./LifecycleCard.vue";
import { isLifecycleCommand, type LifecycleSection } from "./lifecycle";
import { translated } from "./presentation";
import { commands, type Row } from "./projects";
import { text } from "./text";
import {
  askAgent,
  availableAgents,
  conversationCommands,
  isProjectAgent,
  actionPreview,
  localQuery,
  type LocalQuery,
  type Reply,
  type Suggestion,
  type Agent,
  type Thread,
  type Turn,
} from "./conversation";

const props = defineProps<{ project: Row; actor: string; actions: Record<string, string>; owner: boolean }>();
const emit = defineEmits<{
  close: [];
  preview: [turn: Turn];
  refresh: [];
  navigate: [section: LifecycleSection];
}>();
const threads = ref<Thread[]>([]);
const selected = defineModel<string>("thread", { default: "" });
const turns = ref<Turn[]>([]);
const agents = ref<Agent[]>([]);
const agentIndex = ref(-1);
const discovering = ref(true);
const selectedAgent = computed(() => agents.value[agentIndex.value]);
const usingProjectAgent = computed(() => !!selectedAgent.value && isProjectAgent(selectedAgent.value));
const input = ref("");
const pending = ref(false);
const loading = ref(true);
const problem = ref("");
const more = ref(false);
const feed = ref<HTMLElement>();
const receiptMemory = "taxis.lifecycle.receipts." + JSON.stringify([props.actor, props.project.id]);
function savedReceipts() {
  try {
    const value = JSON.parse(sessionStorage.getItem(receiptMemory) ?? "{}");
    return value && typeof value === "object" && !Array.isArray(value)
      ? (value as Record<string, Record<string, unknown>>)
      : {};
  } catch {
    return {};
  }
}
const receipts = ref<Record<string, Record<string, unknown>>>(savedReceipts());
const controller = new AbortController();
const { signal } = controller;
const suggestions = computed(() =>
  conversationCommands.filter((k) => {
    const status = String(props.project.status);
    if (!props.actions[k] || ["closed", "terminated"].includes(status)) return false;
    if (status === "paused")
      return props.owner && ["ResumeProject", "TerminateProject"].includes(k) && Boolean(props.actions[k]);
    if (
      [
        "SetRuntimeBinding",
        "BindRole",
        "ApprovePlan",
        "RejectPlan",
        "PauseProject",
        "ResumeProject",
        "TerminateProject",
        "CloseProject",
      ].includes(k) &&
      !props.owner
    )
      return false;
    if (k === "ResumeProject" || (["PauseProject", "CloseProject"].includes(k) && status !== "active")) return false;
    return true;
  }),
);
const queries = computed(() => {
  const items: { key: LocalQuery; label: string }[] = [{ key: "progress", label: text("项目进展如何？") }];
  if (suggestions.value.includes("StartWork") || suggestions.value.includes("SubmitDeliverable"))
    items.push({ key: "inbox", label: text("我的待办") });
  if (suggestions.value.includes("AcceptWork") || suggestions.value.includes("RequestRework"))
    items.push({ key: "reviews", label: text("待我验收") });
  return items;
});
const examples = computed(() => {
  const prompts = queries.value.map((item) => item.label);
  if (suggestions.value.includes("SavePlanDraft")) prompts.push(text("安排一项工作"));
  if (suggestions.value.includes("BindRole")) prompts.push(text("添加成员"));
  if (suggestions.value.includes("ResumeProject")) prompts.push(text("恢复项目"));
  return prompts;
});
const post = (body: object) => apiPost("/taxis/conversations", { ...body, projectId: props.project.id }, { signal });
function bottom() {
  void nextTick(() => {
    if (feed.value) feed.value.scrollTop = feed.value.scrollHeight;
  });
}
function blank() {
  turns.value = [];
  selected.value = "";
  more.value = false;
  problem.value = "";
  input.value = "";
}
async function history(id: string, older = false) {
  if (loading.value && !id) return;
  loading.value = true;
  problem.value = "";
  try {
    const previous = turns.value;
    const { turns: list } = await post({
      op: "history",
      threadId: id,
      before: older ? previous[0].position : undefined,
    });
    if (signal.aborted) return;
    if (!older && selected.value !== id) input.value = "";
    turns.value = older ? [...list, ...previous] : list;
    selected.value = id;
    more.value = list[0]?.position > 1;
    if (!older) bottom();
  } catch {
    problem.value = text("会话加载失败，请检查项目访问权限并重试。");
  } finally {
    loading.value = false;
  }
}
async function reload() {
  loading.value = true;
  problem.value = "";
  try {
    threads.value = (await post({ op: "list" })).threads;
    if (!signal.aborted && threads.value.length)
      await history(threads.value.find((t) => t.id === selected.value)?.id ?? threads.value[0].id);
  } catch {
    problem.value = text("会话加载失败，请检查项目访问权限并重试。");
  } finally {
    loading.value = false;
  }
}
function send() {
  const agent = selectedAgent.value;
  const prompt = input.value.trim();
  if (!agent || !prompt) return;
  return append(prompt, () => askAgent(agent, props.project, prompt, turns.value, suggestions.value, signal, props.actor));
}

function chooseAction(command: Suggestion["command"]) {
  if (selectedAgent.value || !suggestions.value.includes(command)) return;
  return append(text(commands[command][1]), () => actionPreview({ command }));
}

async function append(prompt: string, reply: () => Reply | Promise<Reply>) {
  if (pending.value || loading.value || discovering.value || signal.aborted) return;
  pending.value = true;
  problem.value = "";
  const threadId = selected.value || randomId();
  const project = props.project;
  const agent = selectedAgent.value;
  let answered = false;
  try {
    const result = await reply();
    answered = true;
    if (signal.aborted) return;
    if (result.suggestion && !suggestions.value.includes(result.suggestion.command)) {
      result.suggestion = undefined;
      result.response = text("当前身份或项目状态无法办理这项操作，请联系项目负责人。");
    }
    const turn: Turn = {
      ...result,
      id: randomId(),
      position: (turns.value.at(-1)?.position ?? 0) + 1,
      revision: Number(project.rev),
      prompt,
    };
    await post({ op: "append", threadId, turn });
    if (signal.aborted) return;
    selected.value = threadId;
    const prior = threads.value.find((t) => t.id === threadId);
    threads.value = [
      { id: threadId, title: prior?.title ?? prompt.slice(0, 48), updatedAt: new Date().toISOString() },
      ...threads.value.filter((t) => t.id !== threadId),
    ];
    turns.value.push(turn);
    if (agent) input.value = "";
    bottom();
  } catch (error) {
    if (signal.aborted) return;
    const message = error instanceof Error ? error.message : "";
    if (agent && !answered) {
      problem.value = text("智能体未能完成本次对话，请重试或选择本地快捷指令。");
      return;
    }
    problem.value = /STALE_REVISION|CONVERSATION_CHANGED/.test(message)
      ? text("会话或项目已更新。请刷新后核对最新内容。")
      : text("本次请求未完成。请重新加载会话，核对后再发送。");
  } finally {
    pending.value = false;
  }
}
function keydown(event: Event) {
  if (!(event instanceof KeyboardEvent) || event.isComposing || event.shiftKey) return;
  event.preventDefault();
  void send();
}
function previewableLifecycle(turn: Turn) {
  const command = turn.suggestion?.command;
  return Boolean(
    command &&
      isLifecycleCommand(command) &&
      !turn.confirmed &&
      turn.id === turns.value.at(-1)?.id &&
      suggestions.value.includes(command),
  );
}
function lifecycleCompleted(turn: Turn, receipt: Record<string, unknown>) {
  receipts.value = { ...receipts.value, [turn.id]: receipt };
  try {
    sessionStorage.setItem(receiptMemory, JSON.stringify(receipts.value));
  } catch {
    // A full or unavailable session store must not hide the confirmed receipt in this view.
  }
  turn.confirmed = true;
  emit("refresh");
}
function receiptRows(receipt?: Record<string, unknown>) {
  if (!receipt) return [];
  const labels: Record<string, string> = {
    status: "项目状态",
    revokedAssignments: "已撤回委派",
    cancelledWork: "已取消工作",
    completedWork: "保留已完成工作",
    activeAssignments: "保留有效委派",
    continuingExecutions: "仍在运行或排队的调用",
    cancellationRequests: "已发出停止请求",
    verificationIssues: "待核实调用",
    resumePendingWork: "待继续检查的计划工作",
    verdict: "目标结论",
  };
  return Object.entries(labels)
    .filter(([key]) => receipt[key] !== undefined && receipt[key] !== null)
    .map(([key, label]) => [
      text(label),
      key === "status" || key === "verdict" ? translated(key, receipt[key]) : String(receipt[key]),
    ] as const);
}
onMounted(() => {
  void reload();
  void availableAgents(signal)
    .then((list) => {
      agents.value = list ?? [];
      agentIndex.value = agents.value.findIndex(isProjectAgent);
    })
    .catch(() => {
      agents.value = [];
    })
    .finally(() => {
      discovering.value = false;
    });
});
onBeforeUnmount(() => controller.abort());
</script>
<template>
  <aside class="conversation" :aria-label="text('项目会话')">
    <header>
      <MessageSquare :size="19" aria-hidden="true" />
      <strong>{{ text("项目会话") }}</strong>
      <el-button link :disabled="pending || loading" @click="blank"><Plus :size="16" />{{ text("新会话") }}</el-button>
      <el-button link :aria-label="text('收起会话')" :disabled="pending" @click="emit('close')"
        ><X :size="18"
      /></el-button>
    </header>
    <div class="scope">{{ project.title }} · {{ text("仅自己可见") }}</div>
    <el-select
      v-if="threads.length"
      :aria-label="text('切换会话')"
      :placeholder="text('新会话')"
      :model-value="selected || undefined"
      :disabled="loading || pending"
      @change="history($event)"
    >
      <el-option
        v-for="thread in threads"
        :key="thread.id"
        :value="thread.id"
        :label="thread.title + ' · ' + new Date(thread.updatedAt).toLocaleString()"
      />
    </el-select>
    <div ref="feed" class="feed" role="log" aria-live="polite">
      <el-button v-if="more" link :loading="loading" :disabled="pending" @click="history(selected, true)">{{
        text("查看更早消息")
      }}</el-button>
      <template v-if="!turns.length && !loading && !problem">
        <h3>{{ text("你想推进哪件事？") }}</h3>
        <p v-if="!selectedAgent">{{ text("选择下方快捷指令查询项目或预览操作。") }}</p>
        <p v-else-if="suggestions.includes('SavePlanDraft')">
          {{
            usingProjectAgent
              ? text("可以说“请让小陈做本月用电分析，我来验收”，再补充要求。核对后由你提交。")
              : text("可以问进度，也可以说“把用电分析交给陈晓，林越验收”。所有操作由你核对后提交。")
          }}
        </p>
        <p v-else-if="suggestions.includes('SubmitDeliverable')">
          {{ text("可以问“我的待办”或“为什么被退回”，再打开办理表单核对原稿。") }}
        </p>
        <p v-else-if="suggestions.includes('AcceptWork')">
          {{ text("可以问“待我验收”，打开对应成果后再决定通过或退回。") }}
        </p>
        <p v-else>{{ text("试试问“项目进展如何？”，查看你有权了解的目标和工作进度。") }}</p>
      </template>
      <article v-for="turn in turns" :key="turn.id">
        <p class="mine">{{ turn.prompt }}</p>
        <p>{{ turn.response }}</p>
        <LifecycleCard
          v-if="turn.suggestion && previewableLifecycle(turn)"
          :turn="turn"
          :project="project"
          :actions="actions"
          @completed="lifecycleCompleted(turn, $event)"
          @navigate="emit('navigate', $event)"
        />
        <div v-else-if="turn.suggestion" class="preview">
          <strong>{{
            text(turn.suggestion.command === "AcceptWork" ? "查看并验收" : commands[turn.suggestion.command][1])
          }}</strong>
          <p v-if="turn.suggestion.title">{{ turn.suggestion.title }}</p>
          <p v-if="turn.suggestion.assignee">
            {{ text(turn.suggestion.command === "SavePlanDraft" ? "责任人" : "成员") }} ·
            {{ turn.suggestion.assignee === "我" ? text("我") : turn.suggestion.assignee }}
          </p>
          <p v-if="turn.suggestion.reviewer">
            {{ text("验收人") }} ·
            {{ ["我", "@me"].includes(turn.suggestion.reviewer) ? text("我") : turn.suggestion.reviewer }}
          </p>
          <p v-if="turn.suggestion.criteria">{{ text("验收标准") }} · {{ turn.suggestion.criteria }}</p>
          <p v-if="turn.suggestion.reason">{{ text("原因") }} · {{ turn.suggestion.reason }}</p>
          <span v-if="turn.confirmed">{{ text("已确认办理") }}</span>
          <span v-else-if="turn.revision !== Number(project.rev)">{{ text("项目已更新，请重新提出请求。") }}</span>
          <span v-else-if="turn.id !== turns.at(-1)?.id">{{ text("请以最新一轮为准。") }}</span>
          <el-button
            v-else-if="suggestions.includes(turn.suggestion.command) && !isLifecycleCommand(turn.suggestion.command)"
            type="primary"
            plain
            :disabled="loading || pending"
            @click="emit('preview', turn)"
            >{{ text("核对并办理") }}</el-button
          >
          <span v-else-if="isLifecycleCommand(turn.suggestion.command)">{{ text("请以最新一轮为准。") }}</span>
          <span v-else>{{ text("当前用户无权执行此操作") }}</span>
          <dl v-if="turn.confirmed && receiptRows(receipts[turn.id]).length" class="receipt">
            <template v-for="[label, value] in receiptRows(receipts[turn.id])" :key="label">
              <dt>{{ label }}</dt>
              <dd>{{ value }}</dd>
            </template>
          </dl>
        </div>
      </article>
      <p v-if="pending">{{ usingProjectAgent ? text("正在核对项目并整理答复…") : text("处理中") }}</p>
    </div>
    <div v-if="problem">
      <el-alert type="warning" :closable="false" :title="problem" />
      <el-button link type="primary" @click="emit('refresh')">{{ text("刷新") }}</el-button>
    </div>
    <div v-if="selectedAgent" class="shortcuts">
      <el-button
        v-for="example in examples"
        :key="example"
        size="small"
        :disabled="loading || pending"
        @click="input = example"
        >{{ example }}</el-button
      >
    </div>
    <template v-else-if="!discovering">
      <div class="shortcuts">
        <el-button
          v-for="query in queries"
          :key="query.key"
          size="small"
          :disabled="loading || pending"
          @click="append(query.label, () => localQuery(project, query.key, actor, signal))"
        >{{ query.label }}</el-button>
      </div>
      <el-button
        v-if="turns.at(-1)?.suggestion && !turns.at(-1)?.confirmed"
        :disabled="loading || pending"
        @click="append(text('放弃建议'), () => ({ response: text('已放弃未确认的建议，业务状态没有变化。') }))"
      >{{ text("放弃建议") }}</el-button>
      <el-select
        v-if="suggestions.length"
        :model-value="null"
        :placeholder="text('选择要预览的操作')"
        :aria-label="text('选择要预览的操作')"
        :disabled="loading || pending"
        @change="chooseAction"
      >
        <el-option
          v-for="command in suggestions"
          :key="command"
          :value="command"
          :label="text(commands[command][1])"
        />
      </el-select>
    </template>
    <el-select v-if="agents.length" v-model="agentIndex" :disabled="pending || discovering" :aria-label="text('对话方式')">
      <el-option v-for="(agent, index) in agents" :key="index" :value="index" :label="agent.name" />
      <el-option :value="-1" :label="text('本地快捷指令')" />
    </el-select>
    <small v-if="discovering">{{ text("正在连接项目智能体…") }}</small>
    <small v-else-if="usingProjectAgent">{{ text("智能体会使用最近六轮对话，按你的权限查询本项目。") }}</small>
    <small v-else-if="agentIndex >= 0">{{ text("将把项目名称、状态和本会话最近六轮内容发给所选平台助手。") }}</small>
    <small v-else-if="!agents.length">{{ text("项目智能体不可用，请检查使用权限。当前仅支持本地快捷指令。") }}</small>
    <div v-if="selectedAgent" class="composer">
      <el-input
        v-model="input"
        :disabled="loading || pending"
        :aria-label="text('会话消息')"
        type="textarea"
        resize="none"
        maxlength="2000"
        :rows="3"
        :placeholder="text('输入问题或操作要求，回车发送')"
        @keydown.enter="keydown"
      />
      <el-button type="primary" :loading="pending" :disabled="discovering || loading || !input.trim()" @click="send()"
        ><Send :size="15" />{{ text("发送") }}</el-button
      >
    </div>
  </aside>
</template>
<style scoped>
.conversation {
  display: flex;
  flex-direction: column;
  gap: 12px;
  border-inline-start: 1px solid var(--el-border-color);
  background: var(--el-bg-color);
  padding: 20px;
  min-height: 0;
  box-sizing: border-box;
  overflow: auto;
  color: var(--el-text-color-primary);
  font-size: 14px;
}
header,
.shortcuts,
.composer {
  display: flex;
  align-items: center;
  gap: 8px;
}
header strong {
  font-size: 17px;
  margin-inline-end: auto;
}
.scope,
small,
.preview span {
  color: var(--el-text-color-regular);
  overflow-wrap: anywhere;
}
.feed {
  flex: 1;
  min-height: 160px;
  overflow: auto;
  overscroll-behavior: contain;
  padding: 4px 3px;
  line-height: 1.6;
}
.feed h3 {
  margin: 16px 0 6px;
}
.feed p {
  white-space: pre-wrap;
  overflow-wrap: anywhere;
  margin: 6px 0 12px;
}
.feed .mine {
  background: var(--el-color-primary-light-9);
  padding: 10px 12px;
  max-width: 86%;
  margin: 16px 0 12px auto;
  width: fit-content;
  border-radius: 12px 12px 2px 12px;
}
.preview {
  border: 1px solid var(--el-border-color);
  border-radius: 10px;
  padding: 12px;
  display: grid;
  gap: 6px;
}
.preview p {
  margin: 0;
}
.receipt {
  display: grid;
  grid-template-columns: minmax(0, 1fr) auto;
  gap: 3px 10px;
  margin: 4px 0 0;
  padding-top: 8px;
  border-top: 1px solid var(--el-border-color-lighter);
  font-size: 12px;
}
.receipt dt {
  color: var(--el-text-color-regular);
}
.receipt dd {
  margin: 0;
  font-variant-numeric: tabular-nums;
  font-weight: 600;
}
.shortcuts {
  flex-wrap: wrap;
}
.el-button + .el-button {
  margin: 0;
}
.el-button svg {
  margin-inline-end: 4px;
}
.composer {
  align-items: end;
}
</style>

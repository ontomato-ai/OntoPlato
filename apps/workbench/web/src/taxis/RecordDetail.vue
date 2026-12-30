<script setup lang="ts">
import { computed, ref, watch } from "vue";
import { ElAlert, ElCheckbox } from "element-plus";
import { apiPost } from "@ontomato/platform-core/utils/api";
import type { Row, Records } from "./projects";
import type { presentation } from "./presentation";
import { text } from "./text";
import { issueReason } from "./guidance";

const props = defineProps<{
  projectId: string;
  row: Row;
  kind: "review" | "delivery" | "plan" | "issue" | "evidence";
  display: ReturnType<typeof presentation>;
  records: Records;
  accepting?: boolean;
}>();
const emit = defineEmits<{ ready: [value?: Row] }>();
const current = ref<Row>();
const previous = ref<Row>();
const problem = ref("");
const previousHidden = ref(false);
const verified = ref(false);
const external = computed(() => !!current.value?.content_ref);
const readable = computed(
  () => !!String(current.value?.content ?? "").trim() || (external.value && !!current.value?.digest),
);
watch([current, verified, () => props.accepting], () => {
  const allowed = !props.accepting || (readable.value && (!external.value || verified.value));
  emit("ready", allowed ? current.value : undefined);
});
watch(
  () => [props.projectId, props.kind, props.row] as const,
  async ([projectId, kind, row], _, cleanup) => {
    const controller = new AbortController();
    const { signal } = controller;
    cleanup(() => controller.abort());
    current.value = previous.value = undefined;
    problem.value = "";
    verified.value = previousHidden.value = false;
    const get = async (type: string, id: string): Promise<Row> => {
      const detail = await apiPost("/taxis/details", { projectId, kind: type, id }, { signal });
      if (detail.id !== id) throw Error();
      return detail;
    };
    try {
      const detail = await get(kind, row.id);
      if (signal.aborted) return;
      current.value = kind === "review" ? { ...detail, content: row.content, digest: row.digest } : detail;
      if (!["review", "delivery"].includes(kind) || Number(detail.revision_no) <= 1) return;
      const prior = props.records.deliveries?.find(
        (v) =>
          row.assignment_id &&
          v.assignment_id === row.assignment_id &&
          v.item_key === row.item_key &&
          Number(v.revision_no) === Number(detail.revision_no) - 1,
      );
      if (!prior) {
        previousHidden.value = true;
        return;
      }
      const earlier = await get("delivery", prior.id);
      if (!signal.aborted) previous.value = earlier;
    } catch {
      if (signal.aborted) return;
      if (current.value) previousHidden.value = true;
      else problem.value = text("详情不可用。请刷新并检查这条记录的查看权限。");
    }
  },
  { immediate: true },
);
</script>

<template>
  <el-alert v-if="problem" type="warning" :title="problem" :closable="false" />
  <section v-else-if="current" class="basis">
    <template v-if="kind === 'evidence'">
      <strong>{{ row.evidence_key }} · {{ text("来源版本") }} {{ row.source_version }}</strong>
      <p>{{ text("来源") }} · {{ current.source_id }}</p>
      <p>{{ text("结论") }} · {{ display.cell(row, "verdict") }}</p>
      <p>{{ text("发生时间") }} · {{ display.cell(row, "occurred_at") }}</p>
      <p v-if="row.valid_until">{{ text("有效期") }} · {{ display.cell(row, "valid_until") }}</p>
    </template>
    <template v-else-if="kind === 'issue'">
      <strong>{{ display.issue(row) }}</strong>
      <p v-if="current.actor_id">{{ text("责任人") }} · {{ display.person(current.actor_id) }}</p>
      <p>{{ text("问题描述") }} · {{ issueReason(String(current.reason)) }}</p>
      <p v-if="current.resolution">{{ text("解决办法") }} · {{ current.resolution }}</p>
      <p v-else>{{ text("待处理") }} · {{ display.person(current.owner_id) }}</p>
    </template>
    <template v-else-if="kind === 'plan'">
      <strong>{{ text("计划") }} {{ row.plan_no }} · {{ display.cell(current, "verdict") }}</strong>
      <p>{{ display.person(current.actor_id) }} · {{ display.cell(current, "decided_at") }}</p>
      <p v-if="current.verdict === 'rejected'">{{ text("退回意见") }} · {{ current.reason }}</p>
      <p v-else-if="String(current.reason).startsWith('Delegated by policy ')">{{ text("按自主推进授权批准") }}</p>
    </template>
    <template v-else>
      <strong
        >{{ current.title }} · {{ display.cell(current, "item_key") }} · {{ text("版本") }}
        {{ current.revision_no }}</strong
      >
      <p>
        {{ text("提交人") }} · {{ display.person(current.submitted_by) }} · {{ display.cell(current, "submitted_at") }}
      </p>
      <p>{{ text("验收标准") }} · {{ current.criteria || text("未单独填写，请与验收人确认交付要求。") }}</p>
      <p v-if="current.purpose && current.purpose !== 'internal'">{{ text("验收用途") }} · {{ current.purpose }}</p>
      <div class="paper">
        <strong>{{ text("成果正文") }}</strong>
        <p v-if="current.content">{{ current.content }}</p>
        <p v-else-if="external">
          {{ text("外部引用") }} · {{ current.content_ref }}<br />{{ text("内容摘要值") }} · {{ current.digest || "—" }}
        </p>
        <el-alert
          v-if="!readable"
          type="warning"
          :title="text('缺少可核对的成果内容。请检查权限或退回补充。')"
          :closable="false"
        />
        <el-checkbox v-if="external && readable && accepting" v-model="verified">{{
          text("我已核对外部原件及摘要值")
        }}</el-checkbox>
      </div>
      <div v-if="current.verdict" class="decision">
        <strong
          >{{ display.cell(current, "verdict") }} · {{ display.person(current.actor_id) }} ·
          {{ display.cell(current, "decided_at") }}</strong
        >
        <p>{{ current.reason === "accepted" ? text("已通过") : current.reason }}</p>
        <p v-if="current.valid_until">{{ text("有效期") }} · {{ display.cell(current, "valid_until") }}</p>
        <el-alert
          v-if="current.verdict === 'accepted' && !current.valid"
          type="warning"
          :closable="false"
          :title="text('这份验收已失效，请勿作为结项依据。')"
        />
      </div>
      <p v-else-if="current.status === 'revoked'">{{ text("已撤销") }}</p>
      <p v-else>{{ text("待验收") }} · {{ display.person(current.reviewer) }}</p>
      <article v-if="previous">
        <strong
          >{{ text("上次验收") }} · {{ text("版本") }} {{ previous.revision_no }} ·
          {{ display.cell(previous, "verdict") }}</strong
        >
        <p>{{ previous.reason }}</p>
        <details>
          <summary>{{ text("查看上次原稿") }}</summary>
          <p v-if="previous.content">{{ previous.content }}</p>
          <p v-else>
            {{ text("外部引用") }} · {{ previous.content_ref }}<br />{{ text("内容摘要值") }} · {{ previous.digest }}
          </p>
        </details>
      </article>
      <p v-else-if="previousHidden">{{ text("当前委派下没有可查看的上一版。") }}</p>
    </template>
  </section>
  <p v-else role="status">{{ text("正在读取办理材料…") }}</p>
</template>

<style scoped>
.basis {
  line-height: 1.65;
  overflow-wrap: anywhere;
  background: var(--el-fill-color-light);
  padding: 14px;
  border-radius: 10px;
  margin: 12px 0 16px;
}
p {
  margin: 5px 0;
  white-space: pre-wrap;
}
.paper {
  background: var(--el-bg-color);
  padding: 12px;
  margin: 12px 0;
  border-radius: 6px;
}
article,
.decision {
  border-top: 1px solid var(--el-border-color);
  margin-top: 10px;
  padding-top: 10px;
}
summary {
  cursor: pointer;
  color: var(--el-color-primary);
}
</style>

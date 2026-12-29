import { computed, ref, watch } from "vue";
import { mountPanel, usePanelContext, usePanelOperation } from "@ontomato/sdk/panel";

const commands = /* OPERATIONS */ {};
const goalOptions = /* GOAL_OPTIONS */ {};
const tabs = {
  goals: "目标与证据",
  plan: "工作图",
  people: "组织成员",
  tasks: "工作委派",
  outputs: "成果",
  review: "验收",
  coordination: "协调",
  decisions: "决策记录",
  summary: "跨项目评估",
};
await mountPanel({
  setup() {
    const { instance } = usePanelContext();
    const section = ref("goals");
    const project = computed(() => instance.state.values.value.project?.primaryKey);
    const plan = computed(() => instance.state.values.value.plan?.primaryKey);
    const filters = (field, value) => [{ field, operator: "eq", value }];
    const selected = ref("");
    const form = ref({});
    const revision = ref("");
    const feedback = ref("");
    const handles = {};
    const actions = computed(() => Object.keys(commands).filter((key) => commands[key][0] === section.value));
    const active = computed(() => commands[selected.value]);
    const recurring = computed(() => ["periodic", "continuous"].includes(form.value.kind));
    const options = computed(() => {
      if (!recurring.value) return goalOptions;
      const { evidence, combined } = goalOptions.criterion;
      return { ...goalOptions, criterion: { evidence, combined } };
    });
    watch(
      () => form.value.kind,
      () => {
        if (recurring.value && !["combined", "evidence"].includes(form.value.criterion))
          form.value.criterion = "";
      },
    );
    const visibleFields = computed(() => {
      if (!active.value) return {};
      const fields = { ...active.value[2] };
      if (!("criterion" in fields)) return fields;
      const { kind, criterion } = form.value;
      if (kind !== "deadline") {
        delete fields.dueAt;
        delete fields.latePolicy;
      }
      if (recurring.value || !["evidence", "combined"].includes(criterion)) delete fields.evidenceKey;
      if (!["quantity", "combined"].includes(criterion)) {
        delete fields.targetQuantity;
        delete fields.unit;
      }
      return fields;
    });
    const submitting = computed(() => !!handles[selected.value]?.running.value);
    let lastRequest;
    function close() {
      selected.value = "";
      lastRequest = null;
    }
    function open(key) {
      feedback.value = "";
      selected.value = key;
      revision.value = "";
      lastRequest = null;
      form.value = {};
      const defaults = { item: "result", kind: "delivery", latePolicy: "record" };
      for (const name of Object.keys(commands[key][2])) {
        form.value[name] = name.endsWith(":bool") ? false : (defaults[name] ?? "");
      }
    }
    watch(
      project,
      (id) => {
        close();
        instance.state.setState({ projectFilter: id ? filters("project_id", id) : null, plan: null });
      },
      { immediate: true },
    );
    watch(
      plan,
      (id) => {
        instance.state.set("planFilter", id ? filters("plan_version_id", id) : null);
      },
      { immediate: true },
    );
    for (const key of Object.keys(commands)) {
      handles[key] = usePanelOperation(key, "apply", {
        available: () => selected.value === key,
        onSettled(receipt) {
          if (receipt.response?.outcome?.kind === "success") {
            close();
            feedback.value = "已保存";
          } else {
            feedback.value = receipt.response?.outcome?.message || "请核对权限、项目版本和输入内容";
          }
        },
      });
    }
    function payloadFor(key) {
      const values = {};
      for (const field of Object.keys(visibleFields.value)) {
        const raw = form.value[field];
        const value = typeof raw === "string" ? raw.trim() : raw;
        const [name, type] = field.split(":");
        if (name === "periodKey" && value === "" && key !== "DefinePeriod") continue;
        if (name === "validUntil" && value === "") continue;
        if (value === "") throw new Error("请填写所有必填项");
        if (type === "number") {
          if (!Number.isSafeInteger(Number(value))) throw new Error("请输入整数");
          values[name] = Number(value);
        } else if (type === "list")
          values[name] = value
            .split(/[,，]/)
            .map((x) => x.trim())
            .filter(Boolean);
        else if (type === "json") values[name] = JSON.parse(value);
        else values[name] = value;
      }
      if (key === "CreateProject" || key === "ReviseGoal") {
        const { projectKey, title, reason, ...goal } = values;
        return key === "CreateProject" ? { projectKey, title, goal } : { goal, reason };
      }
      if (key === "AskMember") values.topic = "question";
      return values;
    }
    async function save() {
      const key = selected.value;
      feedback.value = "";
      try {
        const input = { payload: JSON.stringify(payloadFor(key)) };
        if (key !== "CreateProject") {
          if (!/^\d+$/.test(revision.value)) throw new Error("请填写项目列表中的当前项目版本");
          input.expected_revision = revision.value;
        }
        const signature = JSON.stringify([key, project.value, input]);
        if (lastRequest?.signature !== signature) lastRequest = { signature, id: crypto.randomUUID() };
        await handles[key].run({ ...input, command_id: lastRequest.id });
      } catch (error) {
        feedback.value = error.message;
      }
    }
    return {
      project,
      plan,
      tabs,
      section,
      actions,
      options,
      visibleFields,
      handles,
      commands,
      selected,
      active,
      submitting,
      feedback,
      revision,
      form,
      open,
      close,
      save,
    };
  },
});

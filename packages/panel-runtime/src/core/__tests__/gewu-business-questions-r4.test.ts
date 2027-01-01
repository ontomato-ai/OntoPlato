/* eslint-disable vue/one-component-per-file, vue/require-default-prop */
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { defineComponent, h, nextTick, ref } from "vue";
import { flushPromises, mount } from "@vue/test-utils";

const mocks = vi.hoisted(() => ({
  messages: { success: vi.fn(), warning: vi.fn(), info: vi.fn(), error: vi.fn() },
  confirm: vi.fn(),
}));

vi.mock("ant-design-vue", () => ({
  message: mocks.messages,
  Modal: { confirm: mocks.confirm },
}));
vi.mock("@ant-design/icons-vue", () => {
  const icon = { name: "IconStub", render() { return null; } };
  return { EditOutlined: icon, DeleteOutlined: icon, PlusOutlined: icon, ThunderboltOutlined: icon };
});
vi.mock("@/i18n", () => ({
  t: (key: string, args?: unknown[]) => Array.isArray(args)
    ? String(key).replace(/\{(\d+)\}/g, (_match, index) => String(args[Number(index)] ?? ""))
    : String(key),
}));
vi.mock("@/views/project-workbench/BusinessQuestionEvidenceChain.vue", () => ({
  default: {
    name: "BusinessQuestionEvidenceChain",
    props: ["nodes", "edges", "summary", "emptyText", "requirements"],
    render() { return null; },
  },
}));

import WorkbenchKnowledgeQuestionList from "@/views/project-workbench/WorkbenchKnowledgeQuestionList.vue";
import GewuBusinessQuestions from "../../../../../applications/data-governance/component-package/modeling/builtin/views/GewuBusinessQuestions.vue";
// @ts-expect-error -- test imports the policy module directly without generated declarations
import { businessValidationContext, captureValidationBaseline, evaluateValidationCompletion, sameBusinessValidationContext } from "../../../../../applications/data-governance/component-package/modeling/adapters/question-validation.mjs";

const ModalStub = defineComponent({
  name: "AModal",
  inheritAttrs: false,
  props: {
    open: Boolean,
    title: String,
    width: String,
    okText: String,
    cancelText: String,
    confirmLoading: Boolean,
  },
  emits: ["update:open", "ok", "cancel"],
  setup(props, { slots, emit }) {
    return () => props.open ? h("div", { class: "modal-stub", "data-modal-title": props.title || "" }, [
      h("h3", { class: "modal-title" }, props.title || ""),
      slots.default?.(),
      slots.footer?.(),
      slots.footer ? null : h("div", { class: "modal-built-in-buttons" }, [
        h("button", { type: "button", class: "modal-ok", disabled: props.confirmLoading, onClick: () => emit("ok") }, props.okText || "OK"),
        h("button", { type: "button", class: "modal-cancel", onClick: () => { emit("update:open", false); emit("cancel"); } }, props.cancelText || "Cancel"),
      ]),
    ]) : null;
  },
});
const ButtonStub = defineComponent({
  name: "AButton",
  inheritAttrs: false,
  props: { disabled: Boolean, loading: Boolean, size: String },
  emits: ["click"],
  setup(props, { slots, emit, attrs }) {
    return () => h("button", {
      ...attrs,
      type: "button",
      disabled: Boolean(props.disabled || props.loading),
      "data-loading": props.loading ? "1" : "0",
      onClick: event => emit("click", event),
    }, slots.default?.());
  },
});
const CheckboxStub = defineComponent({
  name: "ACheckbox",
  inheritAttrs: false,
  props: { checked: Boolean, disabled: Boolean, value: [String, Number] },
  emits: ["change", "update:checked"],
  setup(props, { slots, emit }) {
    return () => h("label", { class: "checkbox-stub" }, [
      h("input", {
        type: "checkbox",
        checked: Boolean(props.checked),
        disabled: Boolean(props.disabled),
        onChange: event => {
          const checked = Boolean((event.target as HTMLInputElement).checked);
          emit("update:checked", checked);
          emit("change", { target: { checked } });
        },
      }),
      slots.default?.(),
    ]);
  },
});
const AlertStub = defineComponent({
  name: "AAlert",
  inheritAttrs: false,
  props: { type: String, message: String, description: String },
  setup(props) {
    return () => h("div", { class: "alert-stub", "data-alert-type": props.type || "info" }, [
      h("div", { class: "alert-message" }, props.message || ""),
      props.description ? h("div", { class: "alert-description" }, props.description) : null,
    ]);
  },
});
const InputStub = defineComponent({
  name: "AInput",
  inheritAttrs: false,
  props: { value: [String, Number], disabled: Boolean, placeholder: String, maxlength: [String, Number] },
  emits: ["update:value"],
  setup(props, { emit, attrs }) {
    return () => h("input", {
      ...attrs,
      value: props.value ?? "",
      disabled: Boolean(props.disabled),
      placeholder: props.placeholder,
      maxlength: props.maxlength,
      onInput: event => emit("update:value", (event.target as HTMLInputElement).value),
    });
  },
});
const TextareaStub = defineComponent({
  name: "ATextarea",
  inheritAttrs: false,
  props: { value: [String, Number], disabled: Boolean, placeholder: String, rows: [String, Number] },
  emits: ["update:value"],
  setup(props, { emit, attrs }) {
    return () => h("textarea", {
      ...attrs,
      value: props.value ?? "",
      disabled: Boolean(props.disabled),
      placeholder: props.placeholder,
      rows: props.rows,
      onInput: event => emit("update:value", (event.target as HTMLTextAreaElement).value),
    });
  },
});
const ContainerStub = defineComponent({
  name: "AContainer",
  inheritAttrs: false,
  setup(_props, { slots }) { return () => h("div", slots.default?.()); },
});
const SelectOptionStub = defineComponent({
  name: "ASelectOption",
  props: { value: String },
  setup(props, { slots }) { return () => h("span", { "data-option": props.value || "" }, slots.default?.()); },
});

const stubs = {
  "a-modal": ModalStub,
  "a-button": ButtonStub,
  "a-checkbox": CheckboxStub,
  "a-alert": AlertStub,
  "a-input": InputStub,
  "a-textarea": TextareaStub,
  "a-space": ContainerStub,
  "a-form": ContainerStub,
  "a-form-item": ContainerStub,
  "a-select": ContainerStub,
  "a-select-option": SelectOptionStub,
  "a-dropdown": ContainerStub,
  "a-menu": ContainerStub,
  "a-menu-item": ContainerStub,
  "a-pagination": ContainerStub,
};

function deferred<T>() {
  let resolve!: (value: T | PromiseLike<T>) => void;
  let reject!: (reason?: unknown) => void;
  const promise = new Promise<T>((res, rej) => { resolve = res; reject = rej; });
  return { promise, resolve, reject };
}

function answerText(key: string, args?: unknown[]) {
  return Array.isArray(args)
    ? String(key).replace(/\{(\d+)\}/g, (_match, index) => String(args[Number(index)] ?? ""))
    : String(key);
}

function mountQuestions(options: {
  rows: Record<string, unknown>[];
  bridge?: Record<string, (...args: any[]) => any>;
  requestValidation?: (...args: any[]) => any;
} ) {
  const nativeModelContext = ref<any>({ loaded: true, projectId: 7, ontologyId: 9, canEdit: true });
  const nativeOntologyModel = ref<any>({
    id: 9,
    project_id: 7,
    version: "v1.0",
    status: "published",
    revision: "component-revision-1",
    graph: { classes: [], relationships: [] },
  });
  const busy = ref(false);
  const requestQuestionValidation = vi.fn(options.requestValidation || (async () => "run-1"));
  const requestQuestionExtraction = vi.fn(async () => "extract-run");
  const bridge = {
    readBusinessQuestions: vi.fn(async () => ({ items: options.rows, total: options.rows.length })),
    readQuestionValidations: vi.fn(async () => ({ items: [], total: 0, summary: {} })),
    saveBusinessQuestion: vi.fn(async (row: Record<string, unknown>) => {
      const questionId = String(row.question_id || `q_saved_${Math.random().toString(36).slice(2, 8)}`);
      return completeQuestionReceipt(row, questionId);
    }),
    deleteBusinessQuestion: vi.fn(async (id: string) => ({ question_id: id, deleted: true })),
    ...(options.bridge || {}),
  };
  const context = { nativeModelContext, nativeOntologyModel, busy, requestQuestionValidation, requestQuestionExtraction };
  const wrapper = mount(GewuBusinessQuestions, {
    props: { context },
    attachTo: document.body,
    global: {
      provide: { "gewu.modeling.ops.v1": bridge },
      stubs,
      config: { globalProperties: { $t: answerText } } as any,
    },
  });
  return { wrapper, bridge, context, nativeModelContext, nativeOntologyModel, busy, requestQuestionValidation, requestQuestionExtraction };
}

function modalByTitle(wrapper: any, prefix: string) {
  return wrapper.findAll(".modal-stub").find((modal: any) => (modal.attributes("data-modal-title") || "").startsWith(prefix));
}

function buttonByText(root: any, label: string) {
  return root.findAll("button").find((button: any) => button.text().includes(label));
}

function checkboxByLabel(root: any, label: string) {
  return root.findAll("label").find((item: any) => item.text().includes(label))?.find('input[type="checkbox"]');
}

async function settle() {
  await flushPromises();
  await nextTick();
}

describe("GewuBusinessQuestions R4 mounted controller", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    vi.useRealTimers();
  });
  afterEach(() => {
    vi.useRealTimers();
    document.body.innerHTML = "";
  });

  it("mounts the original list and exposes the native batch validation entry", async () => {
    const rows = [
      { question_id: "q1", title: "问题一", question_text: "问题一正文" },
      { question_id: "q2", title: "问题二", question_text: "问题二正文" },
    ];
    const { wrapper, bridge } = mountQuestions({ rows });
    await settle();
    const list = wrapper.findComponent(WorkbenchKnowledgeQuestionList);
    expect(list.exists()).toBe(true);
    list.vm.$emit("select-node", { key: "question-q1", questionId: "q1", payload: rows[0] });
    await nextTick();
    const detail = modalByTitle(wrapper, "问题一");
    expect(detail?.exists()).toBe(true);
    expect(detail?.text()).toContain("选入批量校验");
    await checkboxByLabel(detail!, "选入批量校验")!.setValue(true);
    await activate(buttonByText(detail!, "批量校验（1）")!);
    await nextTick();
    const batch = modalByTitle(wrapper, "批量校验业务问题");
    expect(batch?.exists()).toBe(true);
    expect(batch?.text()).toContain("校验已选（1）");
    expect(bridge.readBusinessQuestions).toHaveBeenCalled();
    wrapper.unmount();
  });
});
async function openDetail(wrapper: any, row: Record<string, unknown>) {
  const list = wrapper.findComponent(WorkbenchKnowledgeQuestionList);
  list.vm.$emit("select-node", {
    key: `question-${String(row.question_id)}`,
    title: String(row.title || row.question_text),
    questionId: String(row.question_id),
    payload: row,
  });
  await nextTick();
  const detail = modalByTitle(wrapper, String(row.title || row.question_text));
  if (!detail) throw new Error("detail modal missing");
  return detail;
}

async function openBatchForRows(wrapper: any, rows: Record<string, unknown>[]) {
  const detail = await openDetail(wrapper, rows[0]);
  await checkboxByLabel(detail, "选入批量校验")!.setValue(true);
  await nextTick();
  await activate(buttonByText(detail, "批量校验（")!);
  await nextTick();
  const batch = modalByTitle(wrapper, "批量校验业务问题");
  if (!batch) throw new Error("batch modal missing");
  for (const row of rows.slice(1)) {
    await checkboxByLabel(batch, String(row.title || row.question_text))!.setValue(true);
  }
  await nextTick();
  return batch;
}

function completeQuestionReceipt(
  row: Record<string, unknown>,
  questionId: string,
  options: { projectId?: number; changed?: string; readback?: Record<string, unknown> } = {},
) {
  const fields = [
    "question_set_id", "question_set_name", "title", "question_text", "question_type",
    "complexity_level", "scenario_type", "priority", "notes",
    "expected_entities", "expected_relations", "expected_attributes", "expected_datasources",
  ];
  const question: Record<string, unknown> = {
    question_id: questionId,
    project_id: options.projectId ?? 7,
  };
  for (const field of fields) {
    if (row[field] !== undefined) question[field] = row[field];
  }
  Object.assign(question, options.readback || {});
  return {
    question_id: questionId,
    changed: options.changed ?? (row.question_id ? "updated" : "created"),
    question,
  };
}

function currentImportRow(modal: any, label: string) {
  return modal.findAll("div")
    .filter((div: any) => div.text().includes(label) && div.find("button").exists())
    .at(-1)!;
}

async function openImportText(wrapper: any, value?: string) {
  const list = wrapper.findComponent(WorkbenchKnowledgeQuestionList);
  list.vm.$emit("question-action", "import");
  await nextTick();
  const modal = modalByTitle(wrapper, "从需求卡导入业务问题");
  if (!modal) throw new Error("import modal missing");
  if (value !== undefined) await modal.find("textarea").setValue(value);
  await nextTick();
  return modal;
}

async function clickModalOk(modal: any) {
  await activate(modal.find(".modal-ok"));
  await settle();
}

async function activate(wrapper: any) {
  const element = wrapper?.element as HTMLElement | undefined;
  if (!element) throw new Error("clickable element missing");
  element.dispatchEvent(new MouseEvent("click", { bubbles: true, cancelable: true }));
  await settleMicrotasks(2);
}
function record(questionId: string, validationId: string, status: string, validatedAt: string, extra: Record<string, unknown> = {}) {
  return {
    validation_id: validationId,
    question_id: questionId,
    ontology_version_id: 9,
    validation_status: status,
    validated_at: validatedAt,
    ...extra,
  };
}

function validationResult(items: Record<string, unknown>[]) {
  return {
    items,
    total: items.length,
    summary: { total: items.length },
  };
}
async function settleMicrotasks(rounds = 8) {
  for (let index = 0; index < rounds; index += 1) {
    await Promise.resolve();
    await nextTick();
  }
}

describe("P1-03 validation completion requires a new terminal record for this request", () => {
  afterEach(() => {
    vi.useRealTimers();
    document.body.innerHTML = "";
  });

  it("does not report success for an unchanged old validation result and reaches review on timeout", async () => {
    vi.clearAllMocks();
    const row = { question_id: "q1", title: "问题一", question_text: "问题一正文" };
    const old = record("q1", "v_old", "answerable", "2026-01-01T00:00:00Z");
    const readQuestionValidations = vi.fn()
      .mockResolvedValueOnce(validationResult([old]))
      .mockResolvedValue(validationResult([old]));
    const { wrapper } = mountQuestions({ rows: [row], bridge: { readQuestionValidations } });
    await settle();
    const detail = await openDetail(wrapper, row);
    vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout", "Date"] });
    vi.setSystemTime(new Date("2026-02-01T00:00:00Z"));
    await activate(buttonByText(detail, "校验此问题")!);
    await settleMicrotasks();
    expect(readQuestionValidations).toHaveBeenCalledTimes(2);
    await vi.advanceTimersByTimeAsync(2000);
    await settleMicrotasks();
    expect(mocks.messages.success).not.toHaveBeenCalled();
    expect(detail.text()).toContain("仍有");
    const callsBeforeTimeout = readQuestionValidations.mock.calls.length;
    await vi.advanceTimersByTimeAsync(120000);
    await settleMicrotasks();
    expect(mocks.messages.success).not.toHaveBeenCalled();
    expect(detail.text()).toContain("待核对");
    expect(readQuestionValidations.mock.calls.length).toBeGreaterThan(callsBeforeTimeout);
    wrapper.unmount();
  });

  it("accepts a same-status result only when its new validation id and version match this request", async () => {
    vi.clearAllMocks();
    const row = { question_id: "q1", title: "问题一", question_text: "问题一正文" };
    const old = record("q1", "v_old", "answerable", "2026-01-01T00:00:00Z");
    const fresh = record("q1", "v_new", "answerable", "2026-02-01T00:00:03Z");
    const readQuestionValidations = vi.fn()
      .mockResolvedValueOnce(validationResult([old]))
      .mockResolvedValueOnce(validationResult([old]))
      .mockResolvedValue(validationResult([fresh, old]));
    const { wrapper } = mountQuestions({ rows: [row], bridge: { readQuestionValidations } });
    await settle();
    const detail = await openDetail(wrapper, row);
    vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout", "Date"] });
    vi.setSystemTime(new Date("2026-02-01T00:00:00Z"));
    await activate(buttonByText(detail, "校验此问题")!);
    await settleMicrotasks();
    await vi.advanceTimersByTimeAsync(2000);
    await settleMicrotasks();
    expect(mocks.messages.success).toHaveBeenCalledTimes(1);
    expect(mocks.messages.success.mock.calls[0][0]).toContain("已完成并回读确认 1 条");
    expect(detail.text()).toContain("本次校验已完成");
    wrapper.unmount();
  });

  it("keeps processing pending, then completes only on the terminal record and handles partial save", async () => {
    vi.clearAllMocks();
    const q1 = { question_id: "q1", title: "问题一", question_text: "问题一正文" };
    const q2 = { question_id: "q2", title: "问题二", question_text: "问题二正文" };
    const old1 = record("q1", "v_old_1", "answerable", "2026-01-01T00:00:00Z");
    const old2 = record("q2", "v_old_2", "not_answerable", "2026-01-01T00:00:00Z");
    const pending1 = record("q1", "v_new_1", "pending", "2026-02-01T00:00:02Z");
    const terminal1 = record("q1", "v_new_1", "answerable", "2026-02-01T00:00:03Z");
    const partial = validationResult([pending1, old1, old2]);
    const partialWithOne = validationResult([terminal1, old1, old2]);
    let pollIndex = 0;
    const readQuestionValidations = vi.fn(async () => {
      if (readQuestionValidations.mock.calls.length <= 2) return validationResult([old1, old2]);
      pollIndex += 1;
      if (pollIndex === 1) return partial;
      if (pollIndex === 2) return partialWithOne;
      return validationResult([terminal1, record("q2", "v_new_2", "ambiguous", "2026-02-01T00:00:04Z"), old1, old2]);
    });
    const { wrapper } = mountQuestions({ rows: [q1, q2], bridge: { readQuestionValidations } });
    await settle();
    const batch = await openBatchForRows(wrapper, [q1, q2]);
    vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout", "Date"] });
    vi.setSystemTime(new Date("2026-02-01T00:00:00Z"));
    await activate(buttonByText(batch, "校验已选（2）")!);
    await settleMicrotasks();
    await vi.advanceTimersByTimeAsync(2000);
    await settleMicrotasks();
    expect(mocks.messages.success).not.toHaveBeenCalled();
    expect(batch.text()).toContain("0/2");
    await vi.advanceTimersByTimeAsync(5000);
    await settleMicrotasks();
    expect(mocks.messages.success).not.toHaveBeenCalled();
    expect(batch.text()).toContain("1/2");
    await vi.advanceTimersByTimeAsync(5000);
    await settleMicrotasks();
    expect(mocks.messages.success).toHaveBeenCalledTimes(1);
    expect(batch.text()).toContain("本次校验已完成");
    wrapper.unmount();
  });

  it("reports review rather than success for send failure or truncated readback", async () => {
    vi.clearAllMocks();
    const row = { question_id: "q1", title: "问题一", question_text: "问题一正文" };
    const old = record("q1", "v_old", "answerable", "2026-01-01T00:00:00Z");
    const failure = mountQuestions({
      rows: [row],
      bridge: { readQuestionValidations: vi.fn().mockResolvedValue(validationResult([old])) },
      requestValidation: vi.fn(async () => { throw new Error("run timeout"); }),
    });
    await settle();
    const failedDetail = await openDetail(failure.wrapper, row);
    await activate(buttonByText(failedDetail, "校验此问题")!);
    await settle();
    expect(mocks.messages.error).toHaveBeenCalledWith(expect.stringContaining("发起业务问题校验失败"));
    expect(mocks.messages.success).not.toHaveBeenCalled();
    expect(failedDetail.text()).toContain("待核对");
    failure.wrapper.unmount();

    vi.clearAllMocks();
    const readQuestionValidations = vi.fn()
      .mockResolvedValueOnce(validationResult([old]))
      .mockResolvedValueOnce(validationResult([old]))
      .mockRejectedValue(new Error("readback unavailable"));
    const truncated = mountQuestions({ rows: [row], bridge: { readQuestionValidations } });
    await settle();
    const detail = await openDetail(truncated.wrapper, row);
    vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout", "Date"] });
    vi.setSystemTime(new Date("2026-02-01T00:00:00Z"));
    await activate(buttonByText(detail, "校验此问题")!);
    await settleMicrotasks();
    await vi.advanceTimersByTimeAsync(2000);
    await settleMicrotasks();
    await vi.advanceTimersByTimeAsync(120000);
    await settleMicrotasks();
    expect(mocks.messages.success).not.toHaveBeenCalled();
    expect(detail.text()).toContain("待核对");
    truncated.wrapper.unmount();
  });

  it("does not send a validation request when the bridge rejects an incomplete pre-submit baseline", async () => {
    vi.clearAllMocks();
    const row = { question_id: "q1", title: "问题一", question_text: "问题一正文" };
    const readQuestionValidations = vi.fn().mockRejectedValue(
      Object.assign(new Error("validation items missing"), { code: "QUESTION_VALIDATION_READBACK_INCOMPLETE" }),
    );
    const requestValidation = vi.fn(async () => "run-never");
    const mounted = mountQuestions({ rows: [row], bridge: { readQuestionValidations }, requestValidation });
    await settle();
    const detail = await openDetail(mounted.wrapper, row);
    await activate(buttonByText(detail, "校验此问题")!);
    await settle();
    expect(requestValidation).not.toHaveBeenCalled();
    expect(mocks.messages.warning).toHaveBeenCalledWith(expect.stringContaining("无法读取提交前验证基线"));
    expect(mocks.messages.success).not.toHaveBeenCalled();
    mounted.wrapper.unmount();
  });
});
describe("P1-06 request and callback context isolation", () => {
  afterEach(() => {
    vi.useRealTimers();
    document.body.innerHTML = "";
  });

  it("binds ontologyId plus the real business version, ignores revision-only changes, and invalidates A to B while sending", async () => {
    vi.clearAllMocks();
    const rowA = { question_id: "qA", title: "A 问题", question_text: "A 正文" };
    const oldA = record("qA", "v_old_A", "answerable", "2026-01-01T00:00:00Z");
    const newA = record("qA", "v_new_A", "answerable", "2026-02-01T00:00:03Z");
    const readQuestionValidations = vi.fn()
      .mockResolvedValueOnce(validationResult([oldA]))
      .mockResolvedValueOnce(validationResult([oldA]))
      .mockResolvedValue(validationResult([newA]));
    const pendingRequest = deferred<string>();
    const requestValidation = vi.fn(() => pendingRequest.promise);
    const readBusinessQuestions = vi.fn(async () => ({ items: [rowA], total: 1 }));
    const mounted = mountQuestions({
      rows: [rowA],
      bridge: { readQuestionValidations, readBusinessQuestions },
      requestValidation,
    });
    await settle();
    const detail = await openDetail(mounted.wrapper, rowA);
    vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout", "Date"] });
    vi.setSystemTime(new Date("2026-02-01T00:00:00Z"));
    await activate(buttonByText(detail, "校验此问题")!);
    await settleMicrotasks(12);
    expect(requestValidation).toHaveBeenCalledTimes(1);

    mounted.nativeOntologyModel.value = {
      ...mounted.nativeOntologyModel.value,
      revision: "component-revision-2",
    };
    await nextTick();
    await settleMicrotasks(4);
    pendingRequest.resolve("run-A");
    await settleMicrotasks(12);
    await vi.advanceTimersByTimeAsync(2000);
    await settleMicrotasks();
    expect(mocks.messages.success).toHaveBeenCalledTimes(1);
    expect(mocks.messages.success.mock.calls[0][0]).toContain("已完成并回读确认 1 条");
    mounted.wrapper.unmount();
  });

  it("does not leave pending state or polling after A sends then switches to B", async () => {
    vi.clearAllMocks();
    const rowA = { question_id: "qA", title: "A 问题", question_text: "A 正文" };
    const rowB = { question_id: "qB", title: "B 问题", question_text: "B 正文" };
    const oldA = record("qA", "v_old_A", "answerable", "2026-01-01T00:00:00Z");
    const readQuestionValidations = vi.fn(async ({ ontology_version_id }: { ontology_version_id: number }) => (
      ontology_version_id === 9 ? validationResult([oldA]) : validationResult([])
    ));
    const pendingRequest = deferred<string>();
    const requestValidation = vi.fn(() => pendingRequest.promise);
    let loadOntologyId = 9;
    const readBusinessQuestions = vi.fn(async () => ({
      items: loadOntologyId === 9 ? [rowA] : [rowB],
      total: 1,
    }));
    const mounted = mountQuestions({
      rows: [rowA],
      bridge: { readQuestionValidations, readBusinessQuestions },
      requestValidation,
    });
    await settle();
    const detail = await openDetail(mounted.wrapper, rowA);
    vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout", "Date"] });
    await activate(buttonByText(detail, "校验此问题")!);
    await settleMicrotasks(12);
    expect(requestValidation).toHaveBeenCalledTimes(1);
    const callsBeforeSwitch = readQuestionValidations.mock.calls.length;
    loadOntologyId = 10;
    mounted.nativeModelContext.value = { loaded: true, projectId: 7, ontologyId: 10, canEdit: true };
    mounted.nativeOntologyModel.value = { id: 10, project_id: 7, version: "v2.0", revision: "rev-B", graph: {} };
    await nextTick();
    await settleMicrotasks(12);
    expect(modalByTitle(mounted.wrapper, "问题一")).toBeUndefined();
    pendingRequest.resolve("run-A");
    await settleMicrotasks(12);
    await vi.advanceTimersByTimeAsync(120000);
    await settleMicrotasks();
    expect(mocks.messages.success).not.toHaveBeenCalled();
    expect(readQuestionValidations.mock.calls.slice(callsBeforeSwitch).some(([args]) => args.ontology_version_id === 9)).toBe(false);
    mounted.wrapper.unmount();
  });

  it("drops A to B to A and unmount late sends without polling or success", async () => {
    vi.clearAllMocks();
    const rowA = { question_id: "qA", title: "A 问题", question_text: "A 正文" };
    const oldA = record("qA", "v_old_A", "answerable", "2026-01-01T00:00:00Z");
    const readQuestionValidations = vi.fn(async () => validationResult([oldA]));
    const pendingRequest = deferred<string>();
    const requestValidation = vi.fn(() => pendingRequest.promise);
    const mounted = mountQuestions({
      rows: [rowA],
      bridge: { readQuestionValidations },
      requestValidation,
    });
    await settle();
    const detail = await openDetail(mounted.wrapper, rowA);
    vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout", "Date"] });
    await activate(buttonByText(detail, "校验此问题")!);
    await settleMicrotasks(12);
    mounted.nativeModelContext.value = { loaded: true, projectId: 7, ontologyId: 10, canEdit: true };
    mounted.nativeOntologyModel.value = { id: 10, project_id: 7, version: "v2.0", revision: "rev-B", graph: {} };
    await nextTick();
    await settleMicrotasks(12);
    mounted.nativeModelContext.value = { loaded: true, projectId: 7, ontologyId: 9, canEdit: true };
    mounted.nativeOntologyModel.value = { id: 9, project_id: 7, version: "v1.0", revision: "rev-A", graph: {} };
    await nextTick();
    await settleMicrotasks(12);
    const callsBeforeResolve = readQuestionValidations.mock.calls.length;
    pendingRequest.resolve("run-A");
    await settleMicrotasks(12);
    await vi.advanceTimersByTimeAsync(120000);
    await settleMicrotasks();
    expect(mocks.messages.success).not.toHaveBeenCalled();
    expect(readQuestionValidations.mock.calls.length).toBe(callsBeforeResolve);
    mounted.wrapper.unmount();
    expect(vi.getTimerCount()).toBe(0);
  });

  it("invalidates the same ontology id when the real business version changes", async () => {
    vi.clearAllMocks();
    const row = { question_id: "q1", title: "问题一", question_text: "问题一正文" };
    const old = record("q1", "v_old", "answerable", "2026-01-01T00:00:00Z");
    const readQuestionValidations = vi.fn(async () => validationResult([old]));
    const pendingRequest = deferred<string>();
    const requestValidation = vi.fn(() => pendingRequest.promise);
    const mounted = mountQuestions({
      rows: [row],
      bridge: { readQuestionValidations },
      requestValidation,
    });
    await settle();
    const detail = await openDetail(mounted.wrapper, row);
    vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout", "Date"] });
    await activate(buttonByText(detail, "校验此问题")!);
    await settleMicrotasks(12);
    mounted.nativeOntologyModel.value = { ...mounted.nativeOntologyModel.value, version: "v2.0", revision: "rev-2" };
    await nextTick();
    await settleMicrotasks(12);
    pendingRequest.resolve("run-A");
    await settleMicrotasks(12);
    await vi.advanceTimersByTimeAsync(120000);
    await settleMicrotasks();
    expect(mocks.messages.success).not.toHaveBeenCalled();
    mounted.wrapper.unmount();
  });

  it("stops remaining import rows and ignores late edit/delete callbacks after context replacement", async () => {
    vi.clearAllMocks();
    const rowA = { question_id: "qA", title: "A 问题", question_text: "A 正文" };
    const pendingImport = deferred<Record<string, unknown>>();
    const saveBusinessQuestion = vi.fn(() => pendingImport.promise);
    const mounted = mountQuestions({
      rows: [rowA],
      bridge: { saveBusinessQuestion },
    });
    await settle();
    const importModal = await openImportText(mounted.wrapper, JSON.stringify([
      rowA,
      { title: "B 问题", question_text: "B 正文" },
      { title: "C 问题", question_text: "C 正文" },
    ]));
    await clickModalOk(importModal);
    expect(saveBusinessQuestion).toHaveBeenCalledTimes(1);
    mounted.nativeModelContext.value = { loaded: true, projectId: 7, ontologyId: 10, canEdit: true };
    mounted.nativeOntologyModel.value = { id: 10, project_id: 7, version: "v2.0", revision: "rev-B", graph: {} };
    await nextTick();
    await settle();
    pendingImport.resolve({ question_id: "q_new_1", changed: "created", question: { question_id: "q_new_1" } });
    await settle();
    expect(saveBusinessQuestion).toHaveBeenCalledTimes(1);
    expect(mocks.messages.success).not.toHaveBeenCalled();
    expect(modalByTitle(mounted.wrapper, "从需求卡导入业务问题")).toBeUndefined();
    mounted.wrapper.unmount();

    vi.clearAllMocks();
    const pendingEdit = deferred<Record<string, unknown>>();
    const edit = mountQuestions({
      rows: [rowA],
      bridge: { saveBusinessQuestion: vi.fn(() => pendingEdit.promise) },
    });
    await settle();
    const list = edit.wrapper.findComponent(WorkbenchKnowledgeQuestionList);
    list.vm.$emit("question-action", "edit", { payload: rowA, questionId: "qA" });
    await nextTick();
    const editor = modalByTitle(edit.wrapper, "编辑业务问题")!;
    await activate(editor.find(".modal-ok"));
    expect(edit.bridge.saveBusinessQuestion).toHaveBeenCalledTimes(1);
    edit.nativeModelContext.value = { loaded: true, projectId: 7, ontologyId: 10, canEdit: true };
    edit.nativeOntologyModel.value = { id: 10, project_id: 7, version: "v2.0", revision: "rev-B", graph: {} };
    await nextTick();
    await settle();
    pendingEdit.resolve({ question_id: "qA", changed: "updated", question: { question_id: "qA" } });
    await settle();
    expect(mocks.messages.success).not.toHaveBeenCalled();
    edit.wrapper.unmount();

    vi.clearAllMocks();
    const pendingDelete = deferred<{ question_id: string; deleted: boolean }>();
    const deleteBusinessQuestion = vi.fn(() => pendingDelete.promise);
    const deletion = mountQuestions({
      rows: [rowA],
      bridge: { deleteBusinessQuestion },
    });
    await settle();
    let confirmation: { onOk?: () => Promise<unknown> } | null = null;
    mocks.confirm.mockImplementationOnce((config: { onOk?: () => Promise<unknown> }) => { confirmation = config; });
    deletion.wrapper.findComponent(WorkbenchKnowledgeQuestionList).vm.$emit("question-action", "delete", { questionId: "qA", payload: rowA });
    await nextTick();
    expect(confirmation).not.toBeNull();
    const pendingOk = confirmation!.onOk!();
    deletion.nativeModelContext.value = { loaded: true, projectId: 7, ontologyId: 10, canEdit: true };
    deletion.nativeOntologyModel.value = { id: 10, project_id: 7, version: "v2.0", revision: "rev-B", graph: {} };
    await nextTick();
    await settle();
    pendingDelete.resolve({ question_id: "qA", deleted: true });
    await pendingOk;
    await settle();
    expect(deleteBusinessQuestion).toHaveBeenCalledTimes(1);
    expect(mocks.messages.success).not.toHaveBeenCalled();
    deletion.wrapper.unmount();
  });
});

describe("P1-05 row-level import outcomes and trusted receipts", () => {
  afterEach(() => {
    document.body.innerHTML = "";
  });

  it("preserves A saved, retries B fixed, keeps C unknown until the person explicitly confirms it unsaved, and never auto-resubmits A or C", async () => {
    vi.clearAllMocks();
    const calls: string[] = [];
    let bAttempts = 0;
    let cAttempts = 0;
    const save = vi.fn(async (row: Record<string, unknown>) => {
      const title = String(row.title || "");
      calls.push(title);
      if (title === "A 已保存") return completeQuestionReceipt(row, "q_A");
      if (title === "B 失败") {
        bAttempts += 1;
        if (bAttempts === 1) throw Object.assign(new Error("字段不合法"), { status: 422, code: "INVALID_QUESTION" });
        return completeQuestionReceipt(row, "q_B");
      }
      if (title === "C 未知") {
        cAttempts += 1;
        if (cAttempts === 1) throw Object.assign(new Error("socket closed after save"), { outcomeKind: "unknown" });
        return completeQuestionReceipt(row, "q_C");
      }
      if (title === "B 已修正") return completeQuestionReceipt(row, "q_B2");
      throw new Error(`unexpected row ${title}`);
    });
    const { wrapper } = mountQuestions({ rows: [], bridge: { saveBusinessQuestion: save } });
    await settle();
    const importModal = await openImportText(wrapper, JSON.stringify([
      { title: "A 已保存", question_text: "A 正文" },
      { title: "B 失败", question_text: "B 正文" },
      { title: "C 未知", question_text: "C 正文" },
    ]));
    await clickModalOk(importModal);
    expect(calls).toEqual(["A 已保存", "B 失败", "C 未知"]);
    expect(importModal.text()).toContain("已保存（再次重试将跳过）");
    expect(importModal.text()).toContain("明确失败（可重试）");
    expect(importModal.text()).toContain("结果未知，待核对");
    expect(mocks.messages.warning).toHaveBeenCalled();

    await activate(importModal.find(".modal-cancel"));
    await nextTick();
    const reopened = await openImportText(wrapper);
    expect(reopened.find("textarea").element.value).toContain("A 已保存");
    await reopened.find("textarea").setValue(JSON.stringify([
      { title: "C 未知", question_text: "C 正文" },
      { title: "A 已保存", question_text: "A 正文" },
      { title: "B 已修正", question_text: "B 正文" },
    ]));
    await nextTick();
    await clickModalOk(reopened);
    expect(calls).toEqual(["A 已保存", "B 失败", "C 未知"]);
    expect(mocks.messages.warning).toHaveBeenLastCalledWith(expect.stringContaining("不会提交新行或未知行的改写变体"));

    const cRow = currentImportRow(reopened, "C 未知");
    await activate(buttonByText(cRow, "本人确认未保存，允许重试")!);
    expect(mocks.confirm).toHaveBeenCalledTimes(1);
    const confirmation = mocks.confirm.mock.calls[0][0] as { onOk: () => boolean };
    confirmation.onOk();
    await nextTick();
    await clickModalOk(reopened);
    expect(calls.slice(3)).toEqual(["C 未知", "B 已修正"]);
    expect(calls.slice(3)).not.toContain("B 失败");
    expect(mocks.messages.success).toHaveBeenCalled();
    mocks.confirm.mockClear();
    const finalModal = await openImportText(wrapper);
    await activate(buttonByText(finalModal, "开始新批次")!);
    await nextTick();
    expect(mocks.confirm).toHaveBeenCalledTimes(1);
    (mocks.confirm.mock.calls[0][0] as { onOk: () => boolean }).onOk();
    await nextTick();
    expect(finalModal.find("textarea").element.value).toBe("");
    expect(finalModal.text()).toContain("已保存 0 条");
    wrapper.unmount();
  });

  it("retries an unchanged definite failure while C is unknown, verifies an already-written C from trusted readback, and never resends it after reorder or reopen", async () => {
    vi.clearAllMocks();
    const serverRows: Record<string, unknown>[] = [];
    const calls: string[] = [];
    const perRow: Record<string, number> = {};
    let bAttempts = 0;
    const count = (title: string) => { calls.push(title); perRow[title] = (perRow[title] || 0) + 1; };
    const save = vi.fn(async (row: Record<string, unknown>) => {
      const title = String(row.title || "");
      count(title);
      if (title === "A 已保存") {
        const receipt = completeQuestionReceipt(row, "q_A");
        serverRows.push({ ...(receipt.question as Record<string, unknown>) });
        return receipt;
      }
      if (title === "B 明确失败") {
        bAttempts += 1;
        if (bAttempts === 1) throw Object.assign(new Error("字段不合法"), { status: 422, code: "INVALID_QUESTION" });
        const receipt = completeQuestionReceipt(row, "q_B");
        serverRows.push({ ...(receipt.question as Record<string, unknown>) });
        return receipt;
      }
      if (title === "C 超时已写入") {
        const receipt = completeQuestionReceipt(row, "q_C");
        serverRows.push({ ...(receipt.question as Record<string, unknown>) });
        throw Object.assign(new Error("socket closed after save"), { outcomeKind: "unknown" });
      }
      throw new Error(`unexpected row ${title}`);
    });
    const readBusinessQuestions = vi.fn(async () => ({ items: serverRows.map(row => ({ ...row })), total: serverRows.length }));
    const { wrapper } = mountQuestions({ rows: [], bridge: { saveBusinessQuestion: save, readBusinessQuestions } });
    await settle();
    const importModal = await openImportText(wrapper, JSON.stringify([
      { title: "A 已保存", question_text: "A 正文" },
      { title: "B 明确失败", question_text: "B 正文" },
      { title: "C 超时已写入", question_text: "C 正文" },
    ]));
    await clickModalOk(importModal);
    expect(calls).toEqual(["A 已保存", "B 明确失败", "C 超时已写入"]);
    expect(importModal.text()).toContain("已保存（再次重试将跳过）");
    expect(importModal.text()).toContain("明确失败（可重试）");
    expect(importModal.text()).toContain("结果未知，待核对");

    const bRow = currentImportRow(importModal, "B 明确失败");
    await activate(buttonByText(bRow, "重试此明确失败行")!);
    await settle();
    expect(calls).toEqual(["A 已保存", "B 明确失败", "C 超时已写入", "B 明确失败"]);
    expect(perRow).toEqual({ "A 已保存": 1, "B 明确失败": 2, "C 超时已写入": 1 });
    expect(importModal.text()).toContain("结果未知，待核对");

    const cRow = currentImportRow(importModal, "C 超时已写入");
    await activate(buttonByText(cRow, "可信回读核对已写入")!);
    await settle();
    expect(mocks.confirm).toHaveBeenCalledTimes(1);
    const confirmation = mocks.confirm.mock.calls[0][0] as { content: string; onOk: () => boolean };
    expect(confirmation.content).toContain("q_C");
    expect(confirmation.content).toContain("原提交快照");
    expect(confirmation.onOk()).toBe(true);
    await nextTick();
    expect(importModal.text()).toContain("已保存（再次重试将跳过）");
    expect(calls).toEqual(["A 已保存", "B 明确失败", "C 超时已写入", "B 明确失败"]);

    await activate(importModal.find(".modal-cancel"));
    await nextTick();
    const reopened = await openImportText(wrapper);
    await reopened.find("textarea").setValue(JSON.stringify([
      { title: "C 超时已写入", question_text: "C 正文" },
      { title: "A 已保存", question_text: "A 正文" },
      { title: "B 明确失败", question_text: "B 正文" },
    ]));
    await nextTick();
    await clickModalOk(reopened);
    expect(calls).toEqual(["A 已保存", "B 明确失败", "C 超时已写入", "B 明确失败"]);
    expect(perRow).toEqual({ "A 已保存": 1, "B 明确失败": 2, "C 超时已写入": 1 });
    expect(mocks.messages.success).toHaveBeenCalledWith(expect.stringContaining("没有重复保存"));
    expect(modalByTitle(wrapper, "从需求卡导入业务问题")).toBeUndefined();

    const finalModal = await openImportText(wrapper);
    await activate(buttonByText(finalModal, "开始新批次")!);
    await nextTick();
    expect(mocks.confirm).toHaveBeenCalledTimes(2);
    (mocks.confirm.mock.calls[1][0] as { onOk: () => boolean }).onOk();
    await nextTick();
    expect(finalModal.find("textarea").element.value).toBe("");
    wrapper.unmount();
  });

  it("keeps unknown rows unresolved when trusted readback has no permission, is ambiguous, or only matches the title", async () => {
    vi.clearAllMocks();
    const calls: string[] = [];
    let readMode: "empty" | "forbidden" | "ambiguous" | "title-only" = "empty";
    const save = vi.fn(async (row: Record<string, unknown>) => {
      const title = String(row.title || "");
      calls.push(title);
      if (title === "A 已保存") return completeQuestionReceipt(row, "q_A");
      if (title === "B 明确失败") throw Object.assign(new Error("字段不合法"), { status: 422, code: "INVALID_QUESTION" });
      if (title === "C 未知") throw Object.assign(new Error("socket closed after save"), { outcomeKind: "unknown" });
      throw new Error(`unexpected row ${title}`);
    });
    const readBusinessQuestions = vi.fn(async () => {
      if (readMode === "forbidden") throw Object.assign(new Error("无读取权限"), { status: 403, code: "FORBIDDEN" });
      if (readMode === "ambiguous") {
        const matching = { question_id: "q_C1", project_id: 7, title: "C 未知", question_text: "C 正文" };
        return { items: [matching, { ...matching, question_id: "q_C2" }], total: 2 };
      }
      if (readMode === "title-only") {
        return { items: [{ question_id: "q_C", project_id: 7, title: "C 未知", question_text: "完全不同的正文" }], total: 1 };
      }
      return { items: [], total: 0 };
    });
    const { wrapper } = mountQuestions({ rows: [], bridge: { saveBusinessQuestion: save, readBusinessQuestions } });
    await settle();
    const importModal = await openImportText(wrapper, JSON.stringify([
      { title: "A 已保存", question_text: "A 正文" },
      { title: "B 明确失败", question_text: "B 正文" },
      { title: "C 未知", question_text: "C 正文" },
    ]));
    await clickModalOk(importModal);
    expect(calls).toEqual(["A 已保存", "B 明确失败", "C 未知"]);

    readMode = "forbidden";
    await activate(buttonByText(currentImportRow(importModal, "C 未知"), "可信回读核对已写入")!);
    await settle();
    expect(mocks.confirm).not.toHaveBeenCalled();
    expect(mocks.messages.warning).toHaveBeenLastCalledWith(expect.stringContaining("无法完成可信回读核对"));

    readMode = "ambiguous";
    await activate(buttonByText(currentImportRow(importModal, "C 未知"), "可信回读核对已写入")!);
    await settle();
    expect(mocks.confirm).not.toHaveBeenCalled();
    expect(mocks.messages.warning).toHaveBeenLastCalledWith(expect.stringContaining("歧义"));

    readMode = "title-only";
    await activate(buttonByText(currentImportRow(importModal, "C 未知"), "可信回读核对已写入")!);
    await settle();
    expect(mocks.confirm).not.toHaveBeenCalled();
    expect(mocks.messages.warning).toHaveBeenLastCalledWith(expect.stringContaining("不能确认已写入"));
    expect(calls).toEqual(["A 已保存", "B 明确失败", "C 未知"]);
    expect(importModal.text()).toContain("结果未知，待核对");
    wrapper.unmount();
  });

  it("blocks new or rewritten rows while an uncorroborated unknown exists, but still safely retries an exact definite-failure row", async () => {
    vi.clearAllMocks();
    const calls: string[] = [];
    let bAttempts = 0;
    const save = vi.fn(async (row: Record<string, unknown>) => {
      const title = String(row.title || "");
      calls.push(title);
      if (title === "A 已保存") return completeQuestionReceipt(row, "q_A");
      if (title === "B 明确失败") {
        bAttempts += 1;
        if (bAttempts === 1) throw Object.assign(new Error("字段不合法"), { status: 422, code: "INVALID_QUESTION" });
        return completeQuestionReceipt(row, "q_B");
      }
      if (title === "C 未知") throw Object.assign(new Error("socket closed after save"), { outcomeKind: "unknown" });
      throw new Error(`unexpected row ${title}`);
    });
    const { wrapper } = mountQuestions({ rows: [], bridge: { saveBusinessQuestion: save } });
    await settle();
    const importModal = await openImportText(wrapper, JSON.stringify([
      { title: "A 已保存", question_text: "A 正文" },
      { title: "B 明确失败", question_text: "B 正文" },
      { title: "C 未知", question_text: "C 正文" },
    ]));
    await clickModalOk(importModal);
    expect(calls).toEqual(["A 已保存", "B 明确失败", "C 未知"]);

    await importModal.find("textarea").setValue(JSON.stringify([
      { title: "A 已保存", question_text: "A 正文" },
      { title: "B 已修正", question_text: "B 正文" },
      { title: "C 改写变体", question_text: "C 新正文" },
    ]));
    await nextTick();
    await clickModalOk(importModal);
    expect(calls).toEqual(["A 已保存", "B 明确失败", "C 未知"]);
    expect(mocks.messages.warning).toHaveBeenLastCalledWith(expect.stringContaining("没有内容未变的明确失败行可安全重试"));

    await importModal.find("textarea").setValue(JSON.stringify([
      { title: "A 已保存", question_text: "A 正文" },
      { title: "B 明确失败", question_text: "B 正文" },
      { title: "C 未知", question_text: "C 正文" },
    ]));
    await nextTick();
    await clickModalOk(importModal);
    expect(calls).toEqual(["A 已保存", "B 明确失败", "C 未知", "B 明确失败"]);
    expect(importModal.text()).toContain("结果未知，待核对");
    expect(importModal.text()).toContain("已保存（再次重试将跳过）");
    wrapper.unmount();
  });

  it("ignores a trusted-readback confirmation after ontology switch, A to B to A, or unmount", async () => {
    vi.clearAllMocks();
    const serverRows: Record<string, unknown>[] = [];
    const save = vi.fn(async (row: Record<string, unknown>) => {
      const title = String(row.title || "");
      if (title === "A 已保存") {
        const receipt = completeQuestionReceipt(row, "q_A");
        serverRows.push({ ...(receipt.question as Record<string, unknown>) });
        return receipt;
      }
      if (title === "B 明确失败") throw Object.assign(new Error("字段不合法"), { status: 422, code: "INVALID_QUESTION" });
      if (title === "C 未知") {
        const receipt = completeQuestionReceipt(row, "q_C");
        serverRows.push({ ...(receipt.question as Record<string, unknown>) });
        throw Object.assign(new Error("socket closed after save"), { outcomeKind: "unknown" });
      }
      throw new Error(`unexpected row ${title}`);
    });
    const readBusinessQuestions = vi.fn(async () => ({ items: serverRows.map(row => ({ ...row })), total: serverRows.length }));
    const mounted = mountQuestions({ rows: [], bridge: { saveBusinessQuestion: save, readBusinessQuestions } });
    await settle();
    const importModal = await openImportText(mounted.wrapper, JSON.stringify([
      { title: "A 已保存", question_text: "A 正文" },
      { title: "B 明确失败", question_text: "B 正文" },
      { title: "C 未知", question_text: "C 正文" },
    ]));
    await clickModalOk(importModal);
    await activate(buttonByText(currentImportRow(importModal, "C 未知"), "可信回读核对已写入")!);
    await settle();
    expect(mocks.confirm).toHaveBeenCalledTimes(1);
    const staleConfirmation = mocks.confirm.mock.calls[0][0] as { onOk: () => boolean };

    mounted.nativeModelContext.value = { loaded: true, projectId: 7, ontologyId: 10, canEdit: true };
    mounted.nativeOntologyModel.value = { id: 10, project_id: 7, version: "v2.0", revision: "rev-B", graph: {} };
    await nextTick();
    await settle();
    expect(staleConfirmation.onOk()).toBe(false);
    expect(mocks.messages.success).not.toHaveBeenCalled();

    mounted.nativeModelContext.value = { loaded: true, projectId: 7, ontologyId: 9, canEdit: true };
    mounted.nativeOntologyModel.value = { id: 9, project_id: 7, version: "v1.0", revision: "rev-B", graph: {} };
    await nextTick();
    await settle();
    const reopened = await openImportText(mounted.wrapper);
    expect(reopened.text()).toContain("结果未知，待核对");
    mocks.confirm.mockClear();
    await activate(buttonByText(currentImportRow(reopened, "C 未知"), "可信回读核对已写入")!);
    await settle();
    expect(mocks.confirm).toHaveBeenCalledTimes(1);
    const unmountConfirmation = mocks.confirm.mock.calls[0][0] as { onOk: () => boolean };
    mounted.wrapper.unmount();
    expect(unmountConfirmation.onOk()).toBe(false);
    expect(mocks.messages.success).not.toHaveBeenCalled();
  });

  it("keeps empty and conflicting save receipts as unknown and does not overwrite them as generic failures", async () => {
    vi.clearAllMocks();
    const save = vi.fn(async (row: Record<string, unknown>) => {
      if (row.title === "空回执") return {};
      if (row.title === "冲突回执") {
        return {
          question_id: "q_other",
          changed: "created",
          question: { question_id: "q_other", project_id: 7, title: "冲突回执", question_text: "二" },
        };
      }
      return completeQuestionReceipt(row, "q_fallback");
    });
    const { wrapper } = mountQuestions({ rows: [], bridge: { saveBusinessQuestion: save } });
    await settle();
    const importModal = await openImportText(wrapper, JSON.stringify([
      { title: "空回执", question_text: "一" },
      { question_id: "q_conflict", title: "冲突回执", question_text: "二" },
    ]));
    await clickModalOk(importModal);
    expect(save).toHaveBeenCalledTimes(2);
    expect(mocks.messages.success).not.toHaveBeenCalled();
    expect(importModal.text()).toContain("结果未知，待核对");
    expect(importModal.text()).toContain("结果冲突，待核对");
    expect(importModal.text()).not.toContain("已保存（再次重试将跳过）");
    const beforeRetry = save.mock.calls.length;
    await clickModalOk(importModal);
    expect(save.mock.calls.length).toBe(beforeRetry);
    wrapper.unmount();
  });

  it("requires explicit new-batch confirmation and refuses new batch while unknown rows remain", async () => {
    vi.clearAllMocks();
    const pending = deferred<Record<string, unknown>>();
    const save = vi.fn(() => pending.promise);
    const { wrapper } = mountQuestions({ rows: [], bridge: { saveBusinessQuestion: save } });
    await settle();
    const firstModal = await openImportText(wrapper, JSON.stringify([
      { title: "未知行", question_text: "正文" },
    ]));
    await clickModalOk(firstModal);
    expect(save).toHaveBeenCalledTimes(1);
    pending.reject(Object.assign(new Error("socket closed"), { outcomeKind: "unknown" }));
    await settle();
    await activate(buttonByText(firstModal, "开始新批次")!);
    await nextTick();
    expect(mocks.confirm).not.toHaveBeenCalled();
    expect(mocks.messages.warning).toHaveBeenLastCalledWith(expect.stringContaining("未知项"));
    wrapper.unmount();
  });
});

describe("P2-13 native batch validation entry over the original list and evidence chain", () => {
  afterEach(() => {
    document.body.innerHTML = "";
  });

  it("allows multiple checked questions and submits the whole selected set as one request", async () => {
    vi.clearAllMocks();
    const rows = [
      { question_id: "q1", title: "问题一", question_text: "问题一正文" },
      { question_id: "q2", title: "问题二", question_text: "问题二正文" },
    ];
    const { wrapper, requestQuestionValidation } = mountQuestions({ rows });
    await settle();
    const batch = await openBatchForRows(wrapper, rows);
    expect(batch.text()).toContain("校验已选（2）");
    await activate(buttonByText(batch, "校验已选（2）")!);
    await settle();
    expect(requestQuestionValidation).toHaveBeenCalledTimes(1);
    expect(requestQuestionValidation.mock.calls[0][0]).toEqual(["q1", "q2"]);
    wrapper.unmount();
  });

  it("shows the concrete reason when a validation request is not submitted", async () => {
    vi.clearAllMocks();
    const row = { question_id: "q1", title: "问题一", question_text: "问题一正文" };
    const requestValidation = vi.fn(async () => ({
      submitted: false,
      message: "当前对话仍在处理，请完成后再发起校验",
    }));
    const mounted = mountQuestions({ rows: [row], requestValidation });
    await settle();
    const detail = await openDetail(mounted.wrapper, row);
    await activate(buttonByText(detail, "校验此问题")!);
    await settle();
    expect(requestValidation).toHaveBeenCalledTimes(1);
    expect(mocks.messages.warning).toHaveBeenCalledWith(
      "校验请求尚未提交：当前对话仍在处理，请完成后再发起校验",
    );
    expect(mocks.messages.success).not.toHaveBeenCalled();
    mounted.wrapper.unmount();
  });

  it("passes saved question requirements into the evidence empty state before validation", async () => {
    vi.clearAllMocks();
    const row = {
      question_id: "q1",
      title: "问题一",
      question_text: "问题一正文",
      expected_entities: ["会员", "门店"],
      expected_relations: ["会员 登记于 门店"],
      expected_attributes: ["会员 ID"],
    };
    const mounted = mountQuestions({ rows: [row] });
    await settle();
    const detail = await openDetail(mounted.wrapper, row);
    const evidence = detail.findComponent({ name: "BusinessQuestionEvidenceChain" });
    expect(evidence.exists()).toBe(true);
    expect(evidence.props("requirements")).toEqual([
      { key: "objects", label: "待验证对象", values: ["会员", "门店"] },
      { key: "relationships", label: "待验证关系", values: ["会员 登记于 门店"] },
      { key: "attributes", label: "待验证字段", values: ["会员 ID"] },
    ]);
    mounted.wrapper.unmount();
  });

  it("keeps all 201 selections visible, warns at the single-batch limit, and never silently trims", async () => {
    vi.clearAllMocks();
    const rows = Array.from({ length: 201 }, (_, index) => ({
      question_id: `q${index + 1}`,
      title: `问题${index + 1}`,
      question_text: `问题正文${index + 1}`,
    }));
    const { wrapper, requestQuestionValidation } = mountQuestions({ rows });
    await settle();
    const detail = await openDetail(wrapper, rows[0]);
    await checkboxByLabel(detail, "选入批量校验")!.setValue(true);
    await nextTick();
    await activate(buttonByText(detail, "批量校验（1）")!);
    await nextTick();
    const batch = modalByTitle(wrapper, "批量校验业务问题")!;
    await activate(buttonByText(batch, "选择全部")!);
    await nextTick();
    expect(batch.text()).toContain("当前已选 201 / 201 条");
    expect(batch.text()).toContain("单次最多校验 200 条");
    expect(batch.text()).toContain("不会静默裁剪");
    const validate = buttonByText(batch, "校验已选（201）")!;
    expect((validate.element as HTMLButtonElement).disabled).toBe(true);
    await activate(validate);
    await settle();
    expect(requestQuestionValidation).not.toHaveBeenCalled();
    wrapper.unmount();
  });
});
describe("R4 mapping and completion contract", () => {
  it("maps ontologyId to the backend model version and ignores component revision, while rejecting mismatched id/project", () => {
    const context = { loaded: true, projectId: 7, ontologyId: 9 };
    const model = { id: 9, project_id: 7, version: "v3.0", revision: "component-revision-1" };
    const first = businessValidationContext(context, model);
    const revisionOnly = businessValidationContext(context, { ...model, revision: "component-revision-99" });
    expect(first).toEqual({ projectId: 7, ontologyId: 9, businessVersion: "v3.0" });
    expect(sameBusinessValidationContext(first, revisionOnly)).toBe(true);
    expect(sameBusinessValidationContext(first, businessValidationContext(context, { ...model, version: "v4.0" }))).toBe(false);
    expect(businessValidationContext(context, { ...model, id: 10 })).toBeNull();
    expect(businessValidationContext(context, { ...model, project_id: 8 })).toBeNull();
    expect(businessValidationContext(context, { ...model, version: "" })).toBeNull();
  });

  it("evaluates old/new records in either order and rejects wrong version or conflicting ids", () => {
    const context = { projectId: 7, ontologyId: 9, businessVersion: "v3.0" };
    const old = record("q1", "v_old", "answerable", "2026-01-01T00:00:00Z");
    const fresh = record("q1", "v_new", "not_answerable", "2026-02-01T00:00:03Z");
    const baseline = captureValidationBaseline(validationResult([old]), context, ["q1"]);
    const forward = evaluateValidationCompletion({
      payload: validationResult([old, fresh]), context, expectedIds: ["q1"], baseline, submittedAtMs: Date.parse("2026-02-01T00:00:00Z"),
    });
    const reverse = evaluateValidationCompletion({
      payload: validationResult([fresh, old]), context, expectedIds: ["q1"], baseline, submittedAtMs: Date.parse("2026-02-01T00:00:00Z"),
    });
    expect(forward.complete).toBe(true);
    expect(reverse.complete).toBe(true);
    expect(forward.completedRecords.q1.validation_id).toBe("v_new");
    const wrongVersion = evaluateValidationCompletion({
      payload: validationResult([{ ...fresh, ontology_version_id: 10 }]), context, expectedIds: ["q1"], baseline,
      submittedAtMs: Date.parse("2026-02-01T00:00:00Z"),
    });
    expect(wrongVersion.complete).toBe(false);
    const conflict = evaluateValidationCompletion({
      payload: validationResult([{ ...fresh, question_ref: "q_other" }]), context, expectedIds: ["q1"], baseline,
      submittedAtMs: Date.parse("2026-02-01T00:00:00Z"),
    });
    expect(conflict.complete).toBe(false);
    expect(conflict.conflicts).toContain("q1");
  });
});

describe("P1-06 unmount pending validation", () => {
  afterEach(() => {
    vi.useRealTimers();
    document.body.innerHTML = "";
  });

  it("clears timer and pending state when unmounted before send resolves", async () => {
    vi.clearAllMocks();
    const row = { question_id: "q1", title: "问题一", question_text: "问题一正文" };
    const old = record("q1", "v_old", "answerable", "2026-01-01T00:00:00Z");
    const readQuestionValidations = vi.fn(async () => validationResult([old]));
    const pending = deferred<string>();
    const mounted = mountQuestions({
      rows: [row],
      bridge: { readQuestionValidations },
      requestValidation: vi.fn(() => pending.promise),
    });
    await settle();
    const detail = await openDetail(mounted.wrapper, row);
    vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout", "Date"] });
    await activate(buttonByText(detail, "校验此问题")!);
    await settleMicrotasks(12);
    const callsBeforeUnmount = readQuestionValidations.mock.calls.length;
    mounted.wrapper.unmount();
    pending.resolve("run-late");
    await settleMicrotasks(12);
    await vi.advanceTimersByTimeAsync(120000);
    await settleMicrotasks();
    expect(mocks.messages.success).not.toHaveBeenCalled();
    expect(readQuestionValidations.mock.calls.length).toBe(callsBeforeUnmount);
    expect(vi.getTimerCount()).toBe(0);
  });
});

describe("P1-06 pending baseline and rejected send guards", () => {
  afterEach(() => {
    vi.useRealTimers();
    document.body.innerHTML = "";
  });

  it("does not send or show an error when context changes while the pre-submit baseline is pending", async () => {
    vi.clearAllMocks();
    const row = { question_id: "q1", title: "问题一", question_text: "问题一正文" };
    const old = record("q1", "v_old", "answerable", "2026-01-01T00:00:00Z");
    const baseline = deferred<ReturnType<typeof validationResult>>();
    const readQuestionValidations = vi.fn()
      .mockResolvedValueOnce(validationResult([old]))
      .mockReturnValueOnce(baseline.promise)
      .mockResolvedValue(validationResult([]));
    const requestValidation = vi.fn(async () => "run-never");
    const mounted = mountQuestions({
      rows: [row],
      bridge: { readQuestionValidations },
      requestValidation,
    });
    await settle();
    const detail = await openDetail(mounted.wrapper, row);
    vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout", "Date"] });
    await activate(buttonByText(detail, "校验此问题")!);
    await settleMicrotasks(12);
    expect(readQuestionValidations).toHaveBeenCalledTimes(2);
    mounted.nativeModelContext.value = { loaded: true, projectId: 7, ontologyId: 10, canEdit: true };
    mounted.nativeOntologyModel.value = { id: 10, project_id: 7, version: "v2.0", revision: "rev-B", graph: {} };
    await nextTick();
    await settleMicrotasks(12);
    baseline.resolve(validationResult([old]));
    await settleMicrotasks(12);
    await vi.advanceTimersByTimeAsync(120000);
    await settleMicrotasks();
    expect(requestValidation).not.toHaveBeenCalled();
    expect(mocks.messages.success).not.toHaveBeenCalled();
    expect(mocks.messages.error).not.toHaveBeenCalled();
    mounted.wrapper.unmount();
  });

  it("suppresses a rejected send after context replacement and clears its timer", async () => {
    vi.clearAllMocks();
    const row = { question_id: "q1", title: "问题一", question_text: "问题一正文" };
    const old = record("q1", "v_old", "answerable", "2026-01-01T00:00:00Z");
    const readQuestionValidations = vi.fn(async () => validationResult([old]));
    const pending = deferred<string>();
    const requestValidation = vi.fn(() => pending.promise);
    const mounted = mountQuestions({
      rows: [row],
      bridge: { readQuestionValidations },
      requestValidation,
    });
    await settle();
    const detail = await openDetail(mounted.wrapper, row);
    vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout", "Date"] });
    await activate(buttonByText(detail, "校验此问题")!);
    await settleMicrotasks(12);
    expect(requestValidation).toHaveBeenCalledTimes(1);
    mounted.nativeModelContext.value = { loaded: true, projectId: 7, ontologyId: 10, canEdit: true };
    mounted.nativeOntologyModel.value = { id: 10, project_id: 7, version: "v2.0", revision: "rev-B", graph: {} };
    await nextTick();
    await settleMicrotasks(12);
    pending.reject(new Error("late transport failure"));
    await settleMicrotasks(12);
    await vi.advanceTimersByTimeAsync(120000);
    await settleMicrotasks();
    expect(mocks.messages.error).not.toHaveBeenCalled();
    expect(mocks.messages.success).not.toHaveBeenCalled();
    expect(vi.getTimerCount()).toBe(0);
    mounted.wrapper.unmount();
  });
});

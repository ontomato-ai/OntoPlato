import { createHash } from "node:crypto";
import type { RuntimeJsonObject, RuntimeJsonValue } from "@ontomato/contracts/agent-runtime-values";
import { expect, it, vi } from "vitest";
import { panelFormDescriptionSchema } from "@ontomato/contracts/panel-projection";
import { platformSchedulePauseReasonSchema, platformTaskSchema, type PlatformTask, type PlatformTriggerTargets } from "@ontomato/contracts/platform-schedules";
import examples from "../../../../../contracts/examples/platform-schedules.json";
import { createTriggerReadPresenter, presentTriggerForm } from "../trigger-panel-reads";
import { scheduledTaskPanelMessages, scheduledTaskPanelTextEn, scheduledTaskPanelTextZhCn } from "@ontomato/contracts/platform-schedule-text";
import { ownerTranslate } from "./owner-translate";

const action = platformTaskSchema.parse(examples.creates[0].response);
const app = platformTaskSchema.parse(examples.creates.find(item => item.name === "agents-instruction")!.response);
const namedApp = { id: "agents", name: "Agents", icon: "bot", description: null, available: true, unavailableReason: null, taskCount: 1 };

const targetKindLabels = [
  { key: "application", label: "Application" }, { key: "action", label: "Action" }, { key: "workflow", label: "Workflow" },
];
const targets: PlatformTriggerTargets & { applications: typeof namedApp[] } = {
  actions: [{ id: "correct-status", name: "Update status", description: null }],
  workflows: [{ id: "daily-report", name: "Daily report", description: null }],
  applications: [namedApp],
};
const translate = (key: string) => key;

const frequencyValueSchema: RuntimeJsonObject = { anyOf: [
  { properties: { kind: { const: "interval" }, every: { minimum: 1, maximum: 1000 } } },
  { properties: { kind: { const: "weekly" }, weekday: { minimum: 1, maximum: 7 } } },
  { properties: { kind: { const: "monthly" }, day: { minimum: 1, maximum: 31 } } },
] };

// Match the cutover capture's canonical JSON for the entire declared body.
function bodySchemaDigest(schema: RuntimeJsonValue) {
  function normalize(value: RuntimeJsonValue): RuntimeJsonValue {
    if (Array.isArray(value)) return value.map(normalize);
    if (value && typeof value === "object") {
      return Object.fromEntries(Object.keys(value).sort().map(key => [key, normalize(value[key]!)]));
    }
    return value;
  }
  return createHash("sha256").update(JSON.stringify(normalize(schema))).digest("hex");
}

it("presents resolved application fields and passes through the owner's attention", () => {
  const [row] = createTriggerReadPresenter("en", translate).rows([{
    task: { ...app, targetName: "Warehouse assistant" },
    attention: { isRunning: false, needsIntervention: true, attentionGroup: "issues" },
  }], { applications: [namedApp], missingIds: [] });
  expect(row.fields).toMatchObject({
    targetName: "Warehouse assistant", targetIcon: "bot", targetId: "agents", attentionGroup: "issues", executorName: "成员甲",
  });
  expect(row.fieldLabels?.executorName).toBe("platformSchedules.panelFields.executorId");
  expect(row.outputs).toMatchObject({ definitionStatus: "PUBLISHED", targetKind: "application", needsIntervention: true });
});

it("presents canonical trigger source, activation and event settings as readable logic", () => {
  const workflow = platformTaskSchema.parse(examples.creates.find(item => item.name === "weekly-workflow")!.response);
  const task = platformTaskSchema.parse({
    ...workflow,
    frequency: { kind: "event" },
    nextRunAt: null,
    triggerSource: {
      kind: "event",
      ingress: {
        kind: "kafka",
        bootstrapServers: "kafka.internal:9092",
        topic: "review-inbox",
        consumerGroup: "employee-review",
        eventTypes: ["employee.review.requested"],
      },
      orderingKey: "/employeeId",
      maxConcurrency: 2,
    },
    triggerActivation: {
      kind: "workflow",
      id: "procurement-approval",
      inputs: { department: "采购部" },
      requester: "alice",
    },
  });
  const [row] = createTriggerReadPresenter("en", translate).rows([{
    task,
    attention: { isRunning: false, needsIntervention: false, attentionGroup: "idle" },
  }]);
  expect(row.fieldLabels?.triggerLogic).toBe("Trigger logic");
  expect(row.fields.triggerLogic).toContain("Source: event/kafka · topic=review-inbox · consumerGroup=employee-review · eventTypes=employee.review.requested · orderingKey=/employeeId · maxConcurrency=2");
  expect(row.fields.triggerLogic).toContain("Activation: workflow · procurement-approval");
  expect(row.fields.triggerLogic).toContain('"inputs":{"department":"采购部"}');
  expect(row.fields.triggerLogic).toContain('"requester":"alice"');
});

it("presents an agent mailbox activation without losing its instruction and delegation facts", () => {
  const workflow = platformTaskSchema.parse(examples.creates.find(item => item.name === "weekly-workflow")!.response);
  const task = platformTaskSchema.parse({
    ...workflow,
    appId: null,
    formRevision: null,
    targetKind: "agentMailbox",
    targetId: "agent-duty",
    content: {
      instruction: "Check the pending employee review",
      outputMode: "json",
      timeoutMs: 90_000,
      input: { department: "HR" },
      executeAs: "alice",
      onBehalfOf: "alice",
    },
    frequency: { kind: "event" },
    nextRunAt: null,
    triggerSource: { kind: "event", ingress: { kind: "platform" } },
    triggerActivation: {
      kind: "agentMailbox",
      id: "agent-duty",
      instruction: "Check the pending employee review",
      outputMode: "json",
    },
  });
  const [row] = createTriggerReadPresenter("en", translate).rows([{
    task,
    attention: { isRunning: false, needsIntervention: false, attentionGroup: "idle" },
  }]);
  expect(row.fields.triggerLogic).toContain("Source: event/platform");
  expect(row.fields.triggerLogic).toContain("Activation: agentMailbox · agent-duty");
  expect(row.fields.triggerLogic).toContain('"instruction":"Check the pending employee review"');
});

it("projects typed native inputs, clears them when changing the target, and lets an author choose a pending draft", async () => {
  const readApplicationForm = vi.fn(async () => { throw new Error("Unexpected application form"); });
  const form = (task: PlatformTask | undefined, params: Parameters<typeof presentTriggerForm>[2]) =>
    presentTriggerForm(task, action.timeZone, params, targets, { targetKindLabels, frequencyValueSchema, frequencyErrors: [] }, readApplicationForm, translate);
  const edit = panelFormDescriptionSchema.parse(await form(action, {}));
  expect(edit.fields.find(field => field.path === "/task/capabilityContent/runStartParameters")?.control.kind).toBe("string-array");
  expect(edit.values.task).toMatchObject({ capabilityContent: action.content });
  expect(bodySchemaDigest(edit.save.bodySchema)).toBe("2f4d0cd52e1a8149310ab85c767803b09db70ba4131de0da69181388e17b3efc");
  const changed = panelFormDescriptionSchema.parse(await form(action, {
    changedField: "/task/targetKind", values: { task: { targetKind: "workflow", capabilityContent: action.content } },
  }));
  expect(changed.values.task).toMatchObject({ targetId: "", capabilityContent: { inputs: {} } });
  expect(changed.fields.some(field => field.path.endsWith("runStartParameters"))).toBe(false);
  const create = panelFormDescriptionSchema.parse(await form(undefined, {
    values: { task: { title: "Nightly report", targetKind: "workflow", targetId: "daily-report", enabled: false } },
  }));
  expect(create.errors).toEqual([]);
  expect(create.save.path).toContain("enabled=false");
  expect(bodySchemaDigest(create.save.bodySchema)).toBe("b57cd5575464dec797a34b364de6e829b8509c7a2cd3a0af8a81a4b0917e8b5b");
  expect(create.fields.find(field => field.path === "/task/coauthorIds")?.control).toMatchObject({ kind: "reference", multiple: true });
  expect(readApplicationForm).not.toHaveBeenCalled();
});

it("redraws a scheduled task form with the contract's validation in the reader's language, naming each limit", async () => {
  const readApplicationForm = vi.fn(async () => { throw new Error("Unexpected application form"); });
  const form = (title: string, frequencyErrors: string[]) => presentTriggerForm(undefined, action.timeZone, {
    values: { task: { title, targetKind: "action", targetId: "correct-status", frequency: { kind: "interval", every: 1, unit: "hour" } } },
  }, targets, { targetKindLabels, frequencyValueSchema, frequencyErrors }, readApplicationForm, ownerTranslate("zh-CN"));
  expect((await form("x".repeat(256), [])).errors).toEqual([
    { field: "/task/title", code: "value_too_long", message: "最多 255 个字符。" },
  ]);
  expect((await form("Nightly", ["every"])).errors).toEqual([
    { field: "/task/frequency/every", code: "invalid_format", message: "格式不正确。" },
  ]);
});

it("formats localized pause reason and recovery guidance for every pause code and hides redacted placeholder text", () => {
  const zhMessages = scheduledTaskPanelMessages(scheduledTaskPanelTextZhCn);
  const enMessages = scheduledTaskPanelMessages(scheduledTaskPanelTextEn);
  const zhTranslate = (key: string) => zhMessages[key] ?? key;
  const enTranslate = (key: string) => enMessages[key] ?? key;

  for (const code of platformSchedulePauseReasonSchema.options) {
    const [row] = createTriggerReadPresenter("zh-CN", zhTranslate).rows([{
      task: { ...app, pause: { code, message: "Specific detail" }, nextRunAt: null },
      attention: { isRunning: false, needsIntervention: true, attentionGroup: "issues" },
    }], { applications: [namedApp], missingIds: [] });
    expect(row.fields.pauseCode).toBe(code);
    expect(row.fields.pauseReason).toBe(`${zhMessages[`platformSchedules.runError.${code}`]}: Specific detail — ${zhMessages[`platformSchedules.pauseGuidance.${code}`]}`);
    expect(row.fields.pauseMessage).toBe(row.fields.pauseReason);
    expect(row.outputs).toMatchObject({ paused: true, pauseCode: code });
  }

  // Non-executor redacted placeholder ("The trigger is paused") still shows localized reason and guidance.
  const [redacted] = createTriggerReadPresenter("en", enTranslate).rows([{
    task: { ...app, pause: { code: "permission_denied", message: "The trigger is paused" }, nextRunAt: null },
    attention: { isRunning: false, needsIntervention: true, attentionGroup: "issues" },
  }], { applications: [namedApp], missingIds: [] });
  expect(redacted.fields.pauseReason).toBe(
    `${enMessages["platformSchedules.runError.permission_denied"]} — ${enMessages["platformSchedules.pauseGuidance.permission_denied"]}`,
  );
  expect(String(redacted.fields.pauseReason)).not.toContain("The trigger is paused");
});

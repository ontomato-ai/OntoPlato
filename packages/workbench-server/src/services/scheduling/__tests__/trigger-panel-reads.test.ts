import type { RuntimeJsonObject } from "@ontomato/contracts/agent-runtime-values";
import type { FormFieldError } from "@ontomato/contracts/form-fields";
import { expect, it, vi } from "vitest";
import { panelFormDescriptionSchema } from "@ontomato/contracts/panel-projection";
import { platformSchedulePauseReasonSchema, platformTaskRunStatusSchema, platformTaskSchema, type PlatformTask, type PlatformTriggerTargets } from "@ontomato/contracts/platform-schedules";
import examples from "../../../../../contracts/examples/platform-schedules.json";
import { createTriggerReadPresenter, presentTriggerForm } from "../trigger-panel-reads";
import { scheduledTaskPanelMessages, scheduledTaskPanelText, scheduledTaskPanelTextEn, scheduledTaskPanelTextZhCn } from "@ontomato/contracts/platform-schedule-text";
import { ownerTranslate } from "./owner-translate";

const action = platformTaskSchema.parse(examples.creates[0].response);
const app = platformTaskSchema.parse(examples.creates.find(item => item.name === "agents-instruction")!.response);
const namedApp = { id: "agents", name: "Agents", icon: "bot", description: null, available: true, unavailableReason: null, taskCount: 1 };
const operationsApp = { id: "operations", name: "Quality diagnosis", icon: "diagnosis", description: null, available: true, unavailableReason: null, taskCount: 0 };

const targetKindLabels = [
  { key: "agent", label: "Agent" },
  { key: "application", label: "Application" },
  { key: "action", label: "Action" },
  { key: "workflow", label: "Workflow" },
];
const targets: PlatformTriggerTargets & { applications: typeof namedApp[] } = {
  actions: [{ id: "correct-status", name: "Update status", description: null }],
  workflows: [{ id: "daily-report", name: "Daily report", description: null }],
  applications: [namedApp, operationsApp],
};
const translate = (key: string) => key;

const frequencyValueSchema: RuntimeJsonObject = { anyOf: [
  { properties: { kind: { const: "interval" }, every: { minimum: 1, maximum: 1000 } } },
  { properties: { kind: { const: "weekly" }, weekday: { minimum: 1, maximum: 7 } } },
  { properties: { kind: { const: "monthly" }, day: { minimum: 1, maximum: 31 } } },
] };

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

it("projects owner-resolved usernames for creator, executor, coauthors and reviewer instead of raw IDs", () => {
  const [resolved, empty] = createTriggerReadPresenter("zh-CN", translate).rows([
    {
      task: platformTaskSchema.parse({
        ...action,
        creatorId: "10001",
        creatorName: "Alice",
        executorId: "10002",
        executorName: "Bob",
        coauthorIds: ["10003", "10004"],
        coauthorNames: ["Carol", "Dave"],
        reviewedBy: "10005",
        reviewedByName: "Eve",
      }),
      attention: { isRunning: false, needsIntervention: false, attentionGroup: "idle" },
    },
    {
      task: platformTaskSchema.parse({
        ...action,
        coauthorIds: [],
        coauthorNames: [],
        reviewedBy: null,
        reviewedByName: null,
      }),
      attention: { isRunning: false, needsIntervention: false, attentionGroup: "idle" },
    },
  ]);
  expect(resolved.fields).toMatchObject({
    creatorName: "Alice",
    executorName: "Bob",
    coauthorIds: "Carol, Dave",
    reviewedBy: "Eve",
  });
  expect(empty.fields).toMatchObject({
    coauthorIds: "",
    reviewedBy: "",
  });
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

it("presents an HTTP ingress with its access, per-minute limit and the address that receives its events", () => {
  const workflow = platformTaskSchema.parse(examples.creates.find(item => item.name === "weekly-workflow")!.response);
  const source = (ingress: Record<string, unknown>) => createTriggerReadPresenter("en", translate).rows([{
    task: platformTaskSchema.parse({
      ...workflow,
      frequency: { kind: "event" },
      nextRunAt: null,
      triggerSource: { kind: "event", ingress: { kind: "http", eventTypes: ["feedback.submitted"], ...ingress } },
      triggerActivation: { kind: "workflow", id: "feedback", inputs: {} },
    }),
    attention: { isRunning: false, needsIntervention: false, attentionGroup: "idle" },
  }])[0]!.fields.triggerLogic;
  const endpoint = `endpoint=POST /api/data-query/platform/triggers/${workflow.id}/events`;
  expect(source({ access: "public", maxPerMinute: 30 }))
    .toContain(`Source: event/http · access=public · maxPerMinute=30 · ${endpoint} · eventTypes=feedback.submitted`);
  expect(source({})).toContain(`Source: event/http · access=member · ${endpoint} · eventTypes=feedback.submitted`);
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
    presentTriggerForm(task, action.timeZone, params, targets, { targetKindLabels, frequencyValueSchema, draftErrors: [] }, readApplicationForm, translate);
  const edit = panelFormDescriptionSchema.parse(await form(action, {}));
  expect(edit.fields.find(field => field.path === "/task/capabilityContent/runStartParameters")?.control.kind).toBe("string-array");
  expect(edit.values.task).toMatchObject({ capabilityContent: action.content });
  expect(edit.save).toEqual({ method: "POST", path: "/platform/triggers/panel-operation/save", bodySchema: { type: "object" } });
  const changed = panelFormDescriptionSchema.parse(await form(action, {
    changedField: "/task/targetKind", values: { task: { targetKind: "workflow", capabilityContent: action.content } },
  }));
  expect(changed.values.task).toMatchObject({ targetId: "", capabilityContent: { inputs: {} } });
  expect(changed.fields.some(field => field.path.endsWith("runStartParameters"))).toBe(false);
  const create = panelFormDescriptionSchema.parse(await form(undefined, {
    values: { task: { title: "Nightly report", targetKind: "workflow", targetId: "daily-report", enabled: false } },
  }));
  expect(create.errors).toEqual([]);
  expect(create.save).toEqual({ method: "POST", path: "/platform/triggers/panel-operation/create", bodySchema: { type: "object" } });
  expect(create.fields.find(field => field.path === "/task/coauthorIds")?.control).toMatchObject({ kind: "reference", multiple: true });
  expect(readApplicationForm).not.toHaveBeenCalled();
});

it("defaults create and stored agent tasks to the single agent path, hides agents under application, and never falls back to workflows for agentMailbox", async () => {
  const readApplicationForm = vi.fn(async (appId: string, request) => ({
    appId,
    formRevision: `${appId}-v1`,
    fields: [
      { key: "agentId", label: "Agent", type: "select" as const, required: true, defaultValue: null, help: null, refreshOnChange: false,
        options: [{ value: "11111111-1111-4111-8111-111111111111", label: "Analyst", disabled: false, disabledReason: null, description: null }] },
      { key: "instruction", label: "Instruction", type: "text" as const, required: true, defaultValue: null, help: null, multiline: true, placeholder: null, maxLength: 4000 },
    ],
    values: { agentId: request.values.agentId ?? "", instruction: request.values.instruction ?? "" },
    summary: [],
    errors: [],
    submittable: false,
  }));

  const createDefault = panelFormDescriptionSchema.parse(await presentTriggerForm(
    undefined, action.timeZone, {}, targets, { targetKindLabels, frequencyValueSchema, draftErrors: [] }, readApplicationForm, translate,
  ));
  expect(createDefault.values.task).toMatchObject({ targetKind: "agent", appId: "agents" });
  expect(createDefault.fields.some(field => field.path === "/task/appId")).toBe(false);
  expect(createDefault.fields.some(field => field.path === "/task/targetId")).toBe(false);
  expect(createDefault.fields.some(field => field.path === "/agentId")).toBe(true);
  expect(createDefault.fields.some(field => field.path === "/instruction")).toBe(true);

  const editAgent = panelFormDescriptionSchema.parse(await presentTriggerForm(
    app, action.timeZone, {}, targets, { targetKindLabels, frequencyValueSchema, draftErrors: [] }, readApplicationForm, translate,
  ));
  if (app.targetKind !== "application") throw new Error("Expected application trigger fixture");
  expect(editAgent.values.task).toMatchObject({ targetKind: "agent", appId: "agents" });
  expect(editAgent.fields.some(field => field.path === "/task/appId")).toBe(false);
  expect(editAgent.values).toMatchObject({ agentId: app.content.agentId, instruction: app.content.instruction });

  const switchToApp = panelFormDescriptionSchema.parse(await presentTriggerForm(
    undefined, action.timeZone, { changedField: "/task/targetKind", values: { task: { targetKind: "application" } } },
    targets, { targetKindLabels, frequencyValueSchema, draftErrors: [] }, readApplicationForm, translate,
  ));
  const appField = switchToApp.fields.find(field => field.path === "/task/appId");
  expect(appField?.control).toMatchObject({
    kind: "select",
    options: [expect.objectContaining({ value: "operations", label: "Quality diagnosis" })],
  });
  expect(appField?.control.kind === "select" && appField.control.options.some(opt => opt.value === "agents")).toBe(false);

  const mailboxDraft = panelFormDescriptionSchema.parse(await presentTriggerForm(
    undefined, action.timeZone,
    { values: { task: { targetKind: "agentMailbox", targetId: "agent-1" } } },
    targets,
    { targetKindLabels, frequencyValueSchema, draftErrors: [{ field: "/task/targetKind", code: "invalid_option", message: "Invalid option" }] },
    readApplicationForm, translate,
  ));
  expect(mailboxDraft.fields.some(field => field.path === "/task/targetId")).toBe(false);
  expect(mailboxDraft.fields.some(field => field.path === "/task/appId")).toBe(false);
  expect(mailboxDraft.errors).toEqual([{ field: "/task/targetKind", code: "invalid_option", message: "Invalid option" }]);
});

it("forwards Java owner draft validation errors directly without duplicating Zod validation", async () => {
  const readApplicationForm = vi.fn(async () => { throw new Error("Unexpected application form"); });
  const form = (title: string, draftErrors: FormFieldError[]) => presentTriggerForm(undefined, action.timeZone, {
    values: { task: { title, targetKind: "action", targetId: "correct-status", frequency: { kind: "interval", every: 1, unit: "hour" } } },
  }, targets, { targetKindLabels, frequencyValueSchema, draftErrors }, readApplicationForm, ownerTranslate("zh-CN"));
  expect((await form("x".repeat(256), [{ field: "/task/title", code: "value_too_long", message: "最多 255 个字符。" }])).errors).toEqual([
    { field: "/task/title", code: "value_too_long", message: "最多 255 个字符。" },
  ]);
  expect((await form("Nightly", [{ field: "/task/frequency/every", code: "invalid_format", message: "数字必须小于或等于 1000" }])).errors).toEqual([
    { field: "/task/frequency/every", code: "invalid_format", message: "数字必须小于或等于 1000" },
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

it("localizes lastRun across all 8 locales while preserving raw lastRunStatus and workflowStarted semantics", () => {
  const packs = { en: scheduledTaskPanelTextEn, ...scheduledTaskPanelText };
  const baseRun = {
    id: "30000000-0000-4000-8000-000000000001",
    taskId: app.id,
    trigger: "schedule" as const,
    scheduledAt: "2026-12-14T02:25:00Z",
    startedAt: "2026-12-14T02:25:00Z",
    finishedAt: "2026-12-14T02:25:10Z",
    error: null,
    resultSummary: null,
    resultLink: null,
    spendTime: 10_000,
  };
  const workflow = platformTaskSchema.parse(examples.creates.find(item => item.name === "weekly-workflow")!.response);

  for (const locale of ["en", "zh-CN", "zh-TW", "ja", "ar", "fr", "de", "it"] as const) {
    const messages = scheduledTaskPanelMessages(packs[locale]);
    const locTranslate = (key: string) => messages[key] ?? key;
    const presenter = createTriggerReadPresenter(locale, locTranslate);

    for (const status of platformTaskRunStatusSchema.options) {
      const error = status === "failed"
        ? { code: "run_failed" as const, message: "Boom" }
        : status === "skipped"
          ? { code: "prior_run_active" as const, message: "Still running" }
          : null;
      const task = platformTaskSchema.parse({
        ...app,
        activeRunId: status === "running" ? baseRun.id : null,
        lastRun: { ...baseRun, status, error, finishedAt: status === "running" ? null : baseRun.finishedAt },
      });
      const [row] = presenter.rows([{
        task,
        attention: { isRunning: status === "running", needsIntervention: status === "failed", attentionGroup: "idle" },
      }]);
      expect(row.fields.lastRun, `${locale} ${status}`).toBe(messages[`platformSchedules.runStatus.${status}`]);
      expect(row.fields.lastRun, `${locale} ${status}`).not.toBe(status);
      expect(row.fields.lastRunStatus).toBe(status);
      expect(row.outputs?.lastRunStatus).toBe(status);
    }

    const wfTask = platformTaskSchema.parse({
      ...workflow,
      lastRun: { ...baseRun, taskId: workflow.id, status: "completed" },
    });
    const [wfRow] = presenter.rows([{
      task: wfTask,
      attention: { isRunning: false, needsIntervention: false, attentionGroup: "idle" },
    }]);
    expect(wfRow.fields.lastRun, `${locale} workflow completed`).toBe(messages["platformSchedules.runStatus.workflowStarted"]);
    expect(wfRow.fields.lastRunStatus).toBe("completed");
  }

  const [neverRun] = createTriggerReadPresenter("zh-CN", (key) => scheduledTaskPanelMessages(scheduledTaskPanelTextZhCn)[key] ?? key).rows([{
    task: { ...app, lastRun: null },
    attention: { isRunning: false, needsIntervention: false, attentionGroup: "idle" },
  }]);
  expect(neverRun.fields.lastRun).toBe("");
  expect(neverRun.fields.lastRunStatus).toBeUndefined();
});

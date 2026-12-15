import type { RuntimeJsonObject } from "@ontomato/contracts/agent-runtime-values";
import { formFieldKey, formFieldPointer, type FormField, type FormFieldError, type FormValues } from "@ontomato/contracts/form-fields";
import { USER } from "@ontomato/contracts/platform-object-types";
import type {
  PanelFieldTone,
  PanelFormDescription,
  PanelFormField,
  PanelFormValues,
  PanelRecord,
} from "@ontomato/contracts/panel-projection";
import {
  PLATFORM_SCHEDULE_TITLE_MAX,
  type PlatformScheduleApplication, type PlatformScheduleForm, type PlatformScheduleFormRequest,
  type PlatformTask, type PlatformTaskFrequency, type PlatformTaskRun, type PlatformTriggerTargets,
} from "@ontomato/contracts/platform-schedules";
import { frequencyDraft, frequencyOf } from "@ontomato/contracts/platform-schedule-frequency";
import { scheduledTaskFieldLabels, scheduledTaskFrequencyText } from "@ontomato/contracts/platform-schedule-text";
import { environment } from "../../config/environment";

type ReadApplicationForm = (appId: string, request: PlatformScheduleFormRequest) => Promise<PlatformScheduleForm>;

type CapabilityDraftContent = {
  parameters?: RuntimeJsonObject;
  runStartParameters?: string[];
  inputs?: RuntimeJsonObject;
  requester?: string | null;
  goalText?: string | null;
};

const AGENT_TARGET_KIND = "agent";
const AGENT_APP_ID = "agents";

type PanelTargetKind = typeof AGENT_TARGET_KIND | PlatformTask["targetKind"];

type PanelTaskSettings = {
  title: string;
  description: string | null;
  targetKind: PanelTargetKind;
  appId: string;
  targetId: string;
  executorId: string | null;
  coauthorIds: string[];
  frequency: PlatformTaskFrequency;
  timeZone: string;
  notifyEmail: string | null;
  enabled?: boolean;
  capabilityContent: CapabilityDraftContent;
};

function capabilityContent(task: PlatformTask | undefined): CapabilityDraftContent {
  switch (task?.targetKind) {
    case "action": return { parameters: task.content.parameters, runStartParameters: task.content.runStartParameters ?? [] };
    case "workflow": return { inputs: task.content.inputs, requester: task.content.requester ?? "", goalText: task.content.goalText ?? "" };
    default: return {};
  }
}

function initialTaskSettings(task: PlatformTask | undefined, timeZone: string): PanelTaskSettings {
  const isAgentTask = !task || (task.targetKind === "application" && task.appId === AGENT_APP_ID);
  return {
    title: task?.title ?? "",
    description: task?.description ?? "",
    targetKind: isAgentTask ? AGENT_TARGET_KIND : task.targetKind,
    appId: isAgentTask ? AGENT_APP_ID : task.targetKind === "application" ? task.appId : "",
    targetId: isAgentTask || task.targetKind === "application" ? "" : task.targetId,
    executorId: task?.executorId ?? null,
    coauthorIds: task?.coauthorIds ?? [],
    frequency: task?.frequency ?? frequencyOf(frequencyDraft()),
    timeZone: task?.timeZone ?? timeZone,
    notifyEmail: task?.notifyEmail ?? "",
    ...(task ? {} : { enabled: true }),
    capabilityContent: capabilityContent(task),
  };
}

function asRecord(value: unknown): Record<string, unknown> | undefined {
  return value !== null && typeof value === "object" && !Array.isArray(value)
    ? value as Record<string, unknown>
    : undefined;
}

function mergeTaskSettings(
  current: PanelTaskSettings,
  supplied: Partial<PanelTaskSettings>,
  resetContent = false,
): PanelTaskSettings {
  const targetKind = supplied.targetKind ?? current.targetKind;
  const sameKind = targetKind === current.targetKind;
  const selected = targetKind === AGENT_TARGET_KIND
    ? { appId: AGENT_APP_ID, targetId: "" }
    : targetKind === "application"
      ? { appId: supplied.appId ?? (sameKind ? current.appId : ""), targetId: "" }
      : { appId: "", targetId: supplied.targetId ?? (sameKind ? current.targetId : "") };
  const stored = !resetContent && sameKind && selected.targetId === current.targetId ? current.capabilityContent : {};
  const draft = supplied.capabilityContent;
  const content = targetKind === "action"
    ? { parameters: draft?.parameters ?? stored.parameters ?? {}, runStartParameters: draft?.runStartParameters ?? stored.runStartParameters ?? [] }
    : targetKind === "workflow"
      ? { inputs: draft?.inputs ?? stored.inputs ?? {}, requester: draft?.requester ?? stored.requester ?? "", goalText: draft?.goalText ?? stored.goalText ?? "" }
      : {};
  return { ...current, ...supplied, targetKind, ...selected, capabilityContent: content };
}

function extractDraftParameters(values: Readonly<PanelFormValues> | undefined): FormValues {
  if (!values) return {};
  const parameters: FormValues = {};
  for (const [key, value] of Object.entries(values)) {
    if (key !== "task" && typeof value === "string") parameters[key] = value;
  }
  return parameters;
}

type NamedApplication = PlatformScheduleApplication & { name: string; icon?: string };
export interface ScheduledApplicationsStatus {
  applications: NamedApplication[];
  missingIds: string[];
}
export interface TriggerRowFacts {
  task: PlatformTask;
  attention: { isRunning: boolean; needsIntervention: boolean; attentionGroup: string };
}
type TargetKindLabel = { key: string; label: string };
type Translate = (key: string, values?: Record<string, string | number>) => string;
const taskFieldPath = (key: string) => formFieldPointer("/", key);

interface TaskFormParams {
  values?: PanelFormValues;
  changedField?: string | null;
}

interface TaskCreateFormParams extends TaskFormParams {
  defaultAppId?: string;
  defaultAgentId?: string;
}

function runStatusTone(status: PlatformTaskRun["status"]): PanelFieldTone {
  if (status === "completed") return "success";
  if (status === "failed") return "danger";
  if (status === "skipped" || status === "cancelled") return "warning";
  return "info";
}

function formatRunStatus(
  status: PlatformTaskRun["status"],
  targetKind: PlatformTask["targetKind"],
  translate: Translate,
): string {
  if (status === "completed" && targetKind === "workflow") {
    return translate("platformSchedules.runStatus.workflowStarted");
  }
  return translate(`platformSchedules.runStatus.${status}`);
}

function formatDuration(ms: number, translate: Translate): string {
  const seconds = ms / 1000;
  if (seconds < 60) {
    return translate("platformSchedules.duration.seconds", { n: Math.round(seconds * 10) / 10 });
  }
  const whole = Math.round(seconds);
  if (whole < 3600) {
    return translate("platformSchedules.duration.minutes", { m: Math.floor(whole / 60), s: whole % 60 });
  }
  return translate("platformSchedules.duration.hours", { h: Math.floor(whole / 3600), m: Math.floor((whole % 3600) / 60) });
}

const REDACTED_PAUSE_MESSAGE = "The trigger is paused";

function formatRunError(error: NonNullable<PlatformTaskRun["error"]>, translate: Translate): string {
  const head = translate(`platformSchedules.runError.${error.code}`);
  const detail = error.message?.trim();
  return detail && detail !== head ? `${head}: ${detail}` : head;
}

function formatPauseReason(pause: NonNullable<PlatformTask["pause"]>, translate: Translate): string {
  const summary = translate(`platformSchedules.runError.${pause.code}`);
  const guidanceKey = `platformSchedules.pauseGuidance.${pause.code}`;
  const guidance = translate(guidanceKey);
  const detail = pause.message.trim();
  const base = detail && detail !== REDACTED_PAUSE_MESSAGE && detail !== summary
    ? `${summary}: ${detail}`
    : summary;
  return guidance && guidance !== guidanceKey ? `${base} — ${guidance}` : base;
}

function previewMarkdownText(value: string): string {
  return value.replace(/!\[[^\]]*\]\([^)]*\)/g, "")
    .replace(/\[([^\]]+)\]\([^)]*\)/g, "$1")
    .replace(/^\s{0,3}(?:#{1,6}\s+|>\s*|[-*+]\s+)/gm, "")
    .replace(/(\*\*|__|`+)(.*?)\1/g, "$2")
    .replace(/\s+/g, " ").trim();
}

function compactJson(value: unknown, limit = 640): string {
  if (value === undefined || value === null) return "";
  const json = JSON.stringify(value);
  if (!json || json === "{}" || json === "[]") return "";
  return json.length > limit ? `${json.slice(0, limit - 3)}...` : json;
}

function triggerLogicText(task: PlatformTask, locale: string): string {
  const zh = locale.toLowerCase().startsWith("zh");
  const source = task.triggerSource;
  const activation = task.triggerActivation;
  const ingress = source?.kind === "event" ? source.ingress : undefined;
  const sourceParts = source?.kind === "event" && ingress
    ? [
        `event/${ingress.kind}`,
        ...(ingress.kind === "kafka"
          ? [`topic=${ingress.topic}`, `consumerGroup=${ingress.consumerGroup}`]
          : ingress.kind === "rabbitmq" || ingress.kind === "activemq"
            ? [`queue=${ingress.queue}`]
            : ingress.kind === "http"
              ? [
                  `access=${ingress.access ?? "member"}`,
                  ...(ingress.maxPerMinute !== undefined ? [`maxPerMinute=${ingress.maxPerMinute}`] : []),
                  `endpoint=POST ${environment.publicBasePath()}/api/data-query/platform/triggers/${task.id}/events`,
                ]
              : []),
        ...(ingress.eventTypes?.length ? [`eventTypes=${ingress.eventTypes.join(",")}`] : []),
        ...(source.orderingKey ? [`orderingKey=${source.orderingKey}`] : []),
        ...(source.maxConcurrency !== undefined ? [`maxConcurrency=${source.maxConcurrency}`] : []),
        ...(task.ingressSecretConfigured ? ["credentials=configured"] : []),
      ]
    : [source?.kind ?? (task.frequency.kind === "event" ? "event" : "schedule")];
  const activationParts = activation
    ? [activation.kind, activation.id]
    : [task.targetKind, task.targetId ?? task.appId ?? ""];
  const activationConfig = activation
    ? Object.fromEntries(Object.entries(activation).filter(([key]) => !["kind", "id"].includes(key)))
    : task.content;
  const config = compactJson(activationConfig);
  return [
    `${zh ? "触发来源" : "Source"}: ${sourceParts.join(" · ")}`,
    `${zh ? "启动目标" : "Activation"}: ${activationParts.filter(Boolean).join(" · ")}`,
    ...(config ? [`${zh ? "启动参数" : "Parameters"}: ${config}`] : []),
  ].join("\n");
}

function taskRecord(
  { task, attention: { isRunning, needsIntervention, attentionGroup } }: TriggerRowFacts,
  locale: string,
  translate: Translate,
  applicationIcon?: string,
): PanelRecord {
  const stateLabel = task.enabled
    ? (task.pause === null ? translate("platformSchedules.panelFields.stateOn") : translate("platformSchedules.panelFields.statePaused"))
    : translate("platformSchedules.panelFields.stateOff");
  const stateTone: PanelFieldTone = task.enabled ? (task.pause === null ? "success" : "warning") : "info";
  const scheduled = task.status === "PUBLISHED" && task.enabled && task.pause === null;
  const hasLatestResult = task.latestResult !== null;
  const hasEarlierResult = task.latestResult !== null && task.latestResult.runId !== task.lastRun?.id;
  const resultActionState = !hasLatestResult ? "none" : hasEarlierResult ? "earlier" : "latest";
  const resultStateLabel = translate(
    !hasLatestResult
      ? "platformSchedules.card.noResult"
      : hasEarlierResult
        ? "platformSchedules.card.viewEarlierResult"
        : "platformSchedules.card.viewResult",
  );
  const lastRunSummary = (() => {
    const run = task.lastRun;
    if (!run) return "";
    if (run.status === "failed" || run.status === "skipped") {
      return run.error ? formatRunError(run.error, translate) : "";
    }
    const preview = run.resultSummary ? previewMarkdownText(run.resultSummary) : "";
    if (preview) return preview;
    if (run.status === "completed" && run.spendTime !== null) {
      return translate("platformSchedules.duration.took", { time: formatDuration(run.spendTime, translate) });
    }
    return "";
  })();
  const pauseReason = task.pause ? formatPauseReason(task.pause, translate) : "";
  const latestRunId = task.activeRunId ?? task.lastRun?.id ?? "";
  const openPath = latestRunId
    ? `/schedules?taskId=${encodeURIComponent(task.id)}&runId=${encodeURIComponent(latestRunId)}`
    : `/schedules?taskId=${encodeURIComponent(task.id)}`;
  return {
    primaryKey: task.id,
    label: task.title,
    fieldLabels: {
      ...scheduledTaskFieldLabels(translate),
      targetName: translate("platformSchedules.panelFields.targetName"),
      definitionStatus: translate("platformSchedules.panelFields.definitionStatus"),
      version: translate("platformSchedules.panelFields.version"),
      executorId: translate("platformSchedules.panelFields.executorId"),
      executorName: translate("platformSchedules.panelFields.executorId"),
      coauthorIds: translate("platformSchedules.panelFields.coauthorIds"),
      reviewedBy: translate("platformSchedules.panelFields.reviewedBy"),
      stateLabel: translate("platformSchedules.panelFields.state"),
      pauseReason: translate("platformSchedules.panelFields.pauseReason"),
      frequency: translate("platformSchedules.panelSettings.frequency"),
      timeZone: translate("platformSchedules.panelSettings.timeZone"),
      notifyEmail: translate("platformSchedules.panelSettings.notifyEmail"),
      lastRunAt: translate("platformSchedules.panelFields.lastRunAt"),
      lastRunSummary: translate("platformSchedules.panelFields.lastRunSummary"),
      latestResultPath: translate("platformSchedules.panelFields.latestResultPath"),
      latestResultLink: translate("platformSchedules.panelFields.latestResultPath"),
      resultStateLabel: translate("platformSchedules.panelFields.resultStateLabel"),
      triggerLogic: locale.toLowerCase().startsWith("zh") ? "触发逻辑" : "Trigger logic",
    },
    fields: {
      application: task.appId ?? "",
      targetKind: task.targetKind,
      targetId: (task.targetKind === "application" ? task.appId : task.targetId),
      targetName: task.targetName ?? (task.targetKind === "application" ? task.appId : task.targetId),
      ...(applicationIcon && { targetIcon: applicationIcon }),
      status: task.status,
      definitionStatus: translate(`platformSchedules.definitionStatus.${task.status}`),
      version: task.version,
      creatorId: task.creatorId,
      creatorName: task.creatorName ?? task.creatorId,
      executorId: task.executorId,
      executorName: task.executorName ?? task.executorId,
      description: task.description ?? "",
      coauthorIds: (task.coauthorNames ?? task.coauthorIds).join(", "),
      reviewedBy: task.reviewedByName ?? task.reviewedBy ?? "",
      settings: task.summary.map(item => `${item.label}: ${item.value}`).join("; "),
      triggerLogic: triggerLogicText(task, locale),
      state: task.enabled ? (task.pause === null ? "on" : `paused: ${pauseReason}`) : "off",
      stateLabel,
      enabled: task.enabled,
      scheduled,
      revision: task.revision,
      ...(task.activeRunId ? { activeRunId: task.activeRunId } : {}),
      pauseCode: task.pause?.code ?? "",
      ...(task.pause ? { pauseReason, pauseMessage: pauseReason } : {}),
      nextRun: task.nextRunAt ?? "",
      ...(task.nextRunAt ? { nextRunAt: task.nextRunAt } : {}),
      lastRun: task.lastRun ? formatRunStatus(task.lastRun.status, task.targetKind, translate) : "",
      ...(task.lastRun?.status ? { lastRunStatus: task.lastRun.status } : {}),
      ...(task.lastRun?.trigger ? { trigger: task.lastRun.trigger } : {}),
      lastRunFinishedAt: task.lastRun?.finishedAt ?? "",
      frequency: scheduledTaskFrequencyText(task.frequency, locale, translate),
      timeZone: task.timeZone,
      notifyEmail: task.notifyEmail ?? "",
      lastRunAt: task.lastRun?.startedAt ?? "",
      ...(task.lastRun?.startedAt ? { lastRunStartedAt: task.lastRun.startedAt } : {}),
      ...(task.lastRun?.error?.message ? { lastRunError: task.lastRun.error.message } : {}),
      lastRunSummary,
      latestResultPath: task.latestResult?.link.path ?? "",
      ...(task.latestResult ? { latestResultLink: { kind: "json" as const, value: task.latestResult.link } } : {}),
      hasLatestResult,
      hasEarlierResult,
      resultActionState,
      resultStateLabel,
      latestRunId,
      attentionGroup,
      needsIntervention,
    },
    tones: {
      state: stateTone,
      stateLabel: stateTone,
      ...(task.lastRun ? { lastRun: runStatusTone(task.lastRun.status) } : {}),
    },
    outputs: {
      revision: task.revision,
      definitionStatus: task.status,
      targetKind: task.targetKind,
      enabled: task.enabled,
      paused: task.pause !== null,
      pauseCode: task.pause?.code ?? "",
      latestResultPath: task.latestResult?.link.path ?? "",
      hasEarlierResult,
      lastRunStatus: task.lastRun?.status ?? "",
      isRunning,
      needsIntervention,
      attentionGroup,
      latestRunId,
      openPath,
    },
  };
}

function typedField(field: FormField): PanelFormField {
  const { key, label, required, defaultValue, help } = field;
  const common = { path: taskFieldPath(key), label, required, help, readOnly: false, section: "application",
    ...(defaultValue === null ? {} : { defaultValue }) };
  return field.type === "select"
    ? { ...common, control: { kind: "select", options: field.options }, valueSchema: { type: "string" },
      refreshOnChange: field.refreshOnChange }
    : { ...common, control: { kind: "text", multiline: field.multiline, placeholder: field.placeholder, maxLength: field.maxLength },
      valueSchema: { type: "string", maxLength: field.maxLength } };
}

const stringArraySchema = { type: "array", items: { type: "string", minLength: 1 } };
const option = (value: string, label: string, description: string | null = null, reason: string | null = null) => ({
  value, label, description, disabled: reason !== null, disabledReason: reason,
});


function settingsFields(
  targetKind: PanelTargetKind, options: ReturnType<typeof option>[], creating: boolean,
  targetKindLabels: readonly TargetKindLabel[], frequencyValueSchema: RuntimeJsonObject,
  frequencyHelp: string, translate: Translate,
): PanelFormField[] {
  const field = (key: keyof PanelTaskSettings, required = false) => ({
    path: formFieldPointer("/task/", key), label: translate(`platformSchedules.panelSettings.${key}`), required,
    readOnly: false, valueSchema: { type: "string" },
  });
  const capability = (key: string) => ({
    path: formFieldPointer("/task/capabilityContent/", key), label: translate(`platformSchedules.panelSettings.${key}`),
    required: false, readOnly: false, valueSchema: { type: "string" },
  });
  const jsonObject = (key: string): PanelFormField => ({
    ...capability(key), valueSchema: { type: "object" }, control: { kind: "code", language: "json" },
  });
  const isApplicationBacked = targetKind === AGENT_TARGET_KIND || targetKind === "application";
  const targetSelectorField: PanelFormField[] = targetKind === "application"
    ? [{ ...field("appId", true), refreshOnChange: true, control: { kind: "select", options } }]
    : targetKind === "action" || targetKind === "workflow"
      ? [{ ...field("targetId", true), refreshOnChange: true, control: { kind: "select", options } }]
      : [];
  return [
    { ...field("title", true), control: { kind: "text", maxLength: isApplicationBacked ? PLATFORM_SCHEDULE_TITLE_MAX : 255 } },
    { ...field("description"), control: { kind: "text", multiline: true } },
    { ...field("targetKind", true), refreshOnChange: true, control: {
      kind: "select", options: targetKindLabels.map(({ key, label }) => option(key, label)),
    } },
    ...targetSelectorField,
    ...(targetKind === "action" ? [
      jsonObject("parameters"),
      { ...capability("runStartParameters"), control: { kind: "string-array" as const }, valueSchema: stringArraySchema,
        help: translate("platformSchedules.panelSettings.runStartParametersHelp") },
    ] : targetKind === "workflow" ? [
      jsonObject("inputs"),
      { ...capability("requester"), control: { kind: "text" as const }, help: translate("platformSchedules.panelSettings.requesterHelp") },
      { ...capability("goalText"), control: { kind: "text" as const, multiline: true } },
    ] : []),
    { ...field("executorId"), control: { kind: "reference", objectType: USER, multiple: false },
      valueSchema: { type: ["string", "null"] }, help: translate("platformSchedules.panelSettings.executorHelp") },
    { ...field("coauthorIds"), control: { kind: "reference", objectType: USER, multiple: true }, valueSchema: stringArraySchema,
      help: translate("platformSchedules.panelSettings.coauthorHelp") },
    { ...field("frequency", true), control: { kind: "frequency" }, valueSchema: frequencyValueSchema, help: frequencyHelp },
    { ...field("timeZone"), readOnly: true, control: { kind: "text" }, help: frequencyHelp },
    ...(creating ? [{ ...field("enabled"), control: { kind: "switch" as const }, valueSchema: { type: "boolean" },
      help: translate("platformSchedules.panelSettings.createEnabledHelp") }] : []),
    { ...field("notifyEmail"), section: "notifications", control: { kind: "text", maxLength: 320 },
      help: translate("platformSchedules.form.notifyPlaceholder") },
  ];
}

export function createTriggerReadPresenter(locale: string, translate: Translate) {
  return {
    rows(facts: readonly TriggerRowFacts[], directory?: ScheduledApplicationsStatus) {
      const icons = new Map(directory?.applications.map(app => [app.id, app.icon]));
      return facts.map(row => taskRecord(row, locale, translate,
        row.task.targetKind === "application" ? icons.get(row.task.appId) : undefined));
    },
  };
}

export async function presentTriggerForm(
  task: PlatformTask | undefined, serviceZone: string, params: TaskCreateFormParams,
  { applications, actions, workflows }: PlatformTriggerTargets & { applications: NamedApplication[] },
  { targetKindLabels, frequencyValueSchema, draftErrors }: {
    targetKindLabels: readonly TargetKindLabel[];
    frequencyValueSchema: RuntimeJsonObject;
    draftErrors: readonly FormFieldError[];
  },
  readApplicationForm: ReadApplicationForm, translate: Translate,
): Promise<PanelFormDescription> {
  const current = initialTaskSettings(task, serviceZone);
  const supplied = (asRecord(params.values?.task) ?? {}) as Partial<PanelTaskSettings>;
  const errors: FormFieldError[] = [...draftErrors];
  const changed = params.changedField;
  const validate = draftErrors.length === 0 && params.values !== undefined && changed == null;
  if (!task && supplied.targetKind === undefined) {
    if (supplied.appId !== undefined && supplied.appId !== "" && supplied.appId !== AGENT_APP_ID) {
      current.targetKind = "application";
      current.appId = "";
    } else if (supplied.appId === undefined && params.defaultAppId) {
      if (params.defaultAppId === AGENT_TARGET_KIND || params.defaultAppId === AGENT_APP_ID) {
        current.targetKind = AGENT_TARGET_KIND;
        current.appId = AGENT_APP_ID;
      } else if (params.defaultAppId === "application" || params.defaultAppId === "action" || params.defaultAppId === "workflow") {
        current.targetKind = params.defaultAppId;
        current.appId = "";
      } else if (applications.some(app => app.id === params.defaultAppId && app.id !== AGENT_APP_ID && app.available)) {
        current.targetKind = "application";
        current.appId = params.defaultAppId;
      }
    }
  }
  const resetTarget = changed === "/task/targetKind";
  const resetContent = resetTarget || changed === "/task/appId" || changed === "/task/targetId";
  const settings = mergeTaskSettings(current, {
    ...supplied,
    ...(resetTarget && { appId: "", targetId: "" }),
    ...(resetContent && { capabilityContent: {} }),
    timeZone: current.timeZone,
  }, resetContent);
  const isAgent = settings.targetKind === AGENT_TARGET_KIND;
  const isApp = settings.targetKind === "application";
  const isAction = settings.targetKind === "action";
  const isWorkflow = settings.targetKind === "workflow";
  const agentApp = applications.find(app => app.id === AGENT_APP_ID);
  const nonAgentApplications = applications.filter(app => app.id !== AGENT_APP_ID);
  const options = isApp
    ? nonAgentApplications.map(app => ({
        ...option(app.id, app.name, app.description, app.unavailableReason), ...(app.icon && { icon: app.icon }),
      }))
    : isAction
      ? actions.map(target => option(target.id, target.name, target.description))
      : isWorkflow
        ? workflows.map(target => option(target.id, target.name, target.description))
        : [];
  let selectedAppLabel: string | undefined;
  let formAppId: string | undefined;
  if (isAgent) {
    if (!agentApp || !agentApp.available) {
      if (!errors.some(item => item.field === "/task/targetKind")) {
        errors.push({
          field: "/task/targetKind",
          code: "invalid_option",
          message: agentApp?.unavailableReason ?? translate("platformSchedules.form.appUnknown"),
        });
      }
    } else {
      formAppId = AGENT_APP_ID;
      selectedAppLabel = targetKindLabels.find(item => item.key === AGENT_TARGET_KIND)?.label ?? agentApp.name;
    }
  } else if (isApp || isAction || isWorkflow) {
    const selectedId = isApp ? settings.appId : settings.targetId;
    const targetPath = isApp ? "/task/appId" : "/task/targetId";
    const selected = options.find(entry => entry.value === selectedId);
    const unavailable = translate(isApp ? "platformSchedules.form.appUnknown" : "platformSchedules.form.targetUnavailable");
    if (selectedId && !selected) options.push(option(selectedId, selectedId, null, unavailable));
    if ((selectedId && (!selected || selected.disabled)) || (validate && !selectedId)) {
      if (!errors.some(item => item.field === targetPath)) {
        errors.push({ field: targetPath, code: selectedId ? "invalid_option" : "required",
          message: selected?.disabledReason ?? (selectedId ? unavailable : translate("platformSchedules.notice.noApplication")) });
      }
    }
    if (isApp && selected && !selected.disabled) {
      formAppId = settings.appId;
      selectedAppLabel = selected.label;
    }
  }

  const sameApp = formAppId !== undefined && task?.targetKind === "application" && task.appId === formAppId;
  const stored = sameApp ? task.content : {};
  const parameters = extractDraftParameters(params.values);
  const form = formAppId !== undefined ? await readApplicationForm(formAppId, {
    values: resetContent ? {} : {
      ...(!task && formAppId === AGENT_APP_ID && params.defaultAgentId ? { agentId: params.defaultAgentId } : {}),
      ...stored, ...parameters,
    },
    changedField: changed != null && !changed.startsWith("/task/") ? formFieldKey(changed, "/") : null,
    taskId: sameApp ? task.id : null,
    timeZone: settings.timeZone,
  }) : undefined;
  if (validate && form) {
    for (const key of Object.keys(parameters)) if (!Object.hasOwn(form.values, key))
      errors.push({ field: formFieldPointer("/", key), code: "invalid_object", message: translate("platformSchedules.validation.invalidOption") });
    for (const { key, required } of form.fields) if (required && !form.values[key].trim())
      errors.push({ field: formFieldPointer("/", key), code: "required", message: translate("platformSchedules.validation.required") });
  }
  const frequencyHelp = translate(task ? "platformSchedules.form.taskZone" : "platformSchedules.form.serviceZone", { zone: settings.timeZone });
  const appFormErrors = form ? form.errors.map(error => ({ ...error, field: error.field.replace(/^\/values\//, "/") })) : [];
  return {
    fields: [...settingsFields(settings.targetKind, options, task === undefined, targetKindLabels, frequencyValueSchema, frequencyHelp, translate), ...(form?.fields.map(typedField) ?? [])],
    sections: [
      ...(form ? [{ key: "application", title: translate("platformSchedules.form.content", { app: selectedAppLabel! }),
        ...(form.fields.length === 0 && { hint: translate("platformSchedules.form.noFields") }) }] : []),
      { key: "notifications", title: translate("platformSchedules.form.after") },
    ],
    values: { ...form?.values, task: settings },
    errors: [...errors, ...appFormErrors],
    ...(task && { revision: task.revision }),
    save: {
      method: "POST",
      path: task ? "/platform/triggers/panel-operation/save" : "/platform/triggers/panel-operation/create",
      bodySchema: { type: "object" },
    },
  };
}

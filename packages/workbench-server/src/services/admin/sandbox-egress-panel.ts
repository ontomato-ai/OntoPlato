import { z } from "zod";
import { runtimeIdSchema, type RuntimeJsonValue } from "@ontomato/contracts/agent-runtime-values";
import type { FormFieldError, PanelFormOption } from "@ontomato/contracts/form-fields";
import {
  panelFormSaveInputSchema,
  panelReadParameterSchemas,
  type PanelFormDescription,
  type PanelFormField,
  type PanelFormRequest,
  type PanelRecord,
  type PanelRecordQuery,
} from "@ontomato/contracts/panel-projection";
import {
  SANDBOX_EGRESS_POLICY,
  SANDBOX_EGRESS_RECORD,
  SAVE_SANDBOX_EGRESS_POLICY,
} from "@ontomato/contracts/platform-object-types";
import {
  EGRESS_HTTP_METHODS,
  domainEgressPolicySchema,
  normalizeEgressDomainPattern,
  type DomainEgressPolicy,
  type EgressAction,
  type EgressHttpMethod,
  type EgressPolicySnapshot,
  type EgressRecord,
  type EgressRule,
} from "@ontomato/contracts/sandbox-egress";
import { workbenchManagement } from "@ontomato/contracts/workbench-management";
import { tForLocale } from "../../i18n";
import { assertManagement } from "../../identity/management";
import { RuntimeClient } from "../../infrastructure/agent-runtime/client";
import { HttpError } from "../../utils/errors";
import { cachedZodToRuntimeJsonSchema } from "../../utils/zod-json-schema";
import { zodIssuesToFieldErrors } from "../../utils/zod-field-errors";
import type { AssistantOwner } from "../assistant/store";
import { readPrincipalDirectory } from "../identity/principal-directory";
import {
  defaultDraftInput,
  runWithHttpRefusal,
  selectedTargetSchema,
} from "../product-panels/local-operations";
import {
  defaultRegisteredJavaCall,
  localReadRegistration,
  readyPayload,
  type RegisteredDataReadContext,
  type RegisteredDataReadRegistration,
} from "../product-panels/registered-data-read";
import type {
  PanelOperationHost,
  PanelServerOperation,
  SinglePanelOperationOutcome,
} from "../product-panels/server-operations";

type FormInputs = Pick<PanelFormRequest, "values" | "changedField">;

const POLICY_PRIMARY_KEY = "domain";
const policyTargetSchema = selectedTargetSchema(SANDBOX_EGRESS_POLICY, z.literal(POLICY_PRIMARY_KEY));
const saveInputSchema = panelFormSaveInputSchema.omit({ revision: true }).strict();
const savedPolicyResultSchema = z.object({ id: z.literal(POLICY_PRIMARY_KEY) }).strict();
const egressReadApproval = z.literal(workbenchManagement.settingsEgressRead.id);

const recordQueryInputSchema = z.object({
  decision: panelReadParameterSchemas.egressDecision.optional(),
  sourceKind: panelReadParameterSchemas.egressSourceKind.optional(),
  method: panelReadParameterSchemas.egressMethod.optional(),
  keyword: z.string().optional(),
  page: panelReadParameterSchemas.page.optional(),
  cursor: z.string().regex(/^\d+$/).optional(),
  size: z.number().int().positive().max(100).optional(),
}).strict();

const formRuleRowSchema = z.object({
  domain: z.string(),
  methods: z.array(z.string()).optional(),
  action: z.enum(["allow", "ask", "deny"]),
  note: z.string().optional(),
});

const egressPolicyFormValuesSchema = z.object({
  defaultAction: z.enum(["inherit", "ask", "deny"]),
  rules: z.array(formRuleRowSchema),
});

interface FormRuleDraft {
  domain: string;
  methods: string[];
  action: EgressAction;
  note: string;
}

interface EgressPolicyDraftValues {
  defaultAction: "inherit" | "ask" | "deny";
  rules: FormRuleDraft[];
}

const VALID_METHODS = new Set<string>(EGRESS_HTTP_METHODS);

function createRuntime(owner: AssistantOwner) {
  return new RuntimeClient(owner.domainId, undefined, owner.userId);
}

function actionTone(action: EgressAction): "success" | "warning" | "danger" {
  return action === "allow" ? "success" : action === "ask" ? "warning" : "danger";
}

function actionLabel(action: EgressAction, locale?: string): string {
  return tForLocale(locale, `panels.sandboxEgress.actions.${action}`);
}

function methodsLabel(methods: readonly string[] | undefined, locale?: string): string {
  return methods && methods.length > 0 ? methods.join(", ") : tForLocale(locale, "panels.sandboxEgress.allMethods");
}

function formOption(value: string, label: string): PanelFormOption {
  return {
    value,
    label,
    description: null,
    disabled: false,
    disabledReason: null,
  };
}

function toInitialFormValues(snapshot: EgressPolicySnapshot): EgressPolicyDraftValues {
  return {
    defaultAction: snapshot.domain.defaultAction ?? "inherit",
    rules: snapshot.domain.rules.map((rule) => ({
      domain: rule.domain,
      methods: [...(rule.methods ?? [])],
      action: rule.action,
      note: rule.note ?? "",
    })),
  };
}

function parseEgressPolicyDraft(
  rawValues: Record<string, unknown>,
  locale?: string,
): { values: EgressPolicyDraftValues; payload?: DomainEgressPolicy; errors: FormFieldError[] } {
  const t = (key: string) => tForLocale(locale, `panels.sandboxEgress.errors.${key}`);
  const errors: FormFieldError[] = [];

  const rawDefault = rawValues.defaultAction;
  let formDefaultAction: "inherit" | "ask" | "deny" = "inherit";
  let payloadDefaultAction: "ask" | "deny" | null = null;
  if (rawDefault === null || rawDefault === undefined || rawDefault === "inherit") {
    formDefaultAction = "inherit";
    payloadDefaultAction = null;
  } else if (rawDefault === "ask" || rawDefault === "deny") {
    formDefaultAction = rawDefault;
    payloadDefaultAction = rawDefault;
  } else {
    errors.push({ field: "/defaultAction", code: "invalid_option", message: t("invalidDefaultAction") });
  }

  const rawRules = rawValues.rules;
  if (rawRules !== undefined && !Array.isArray(rawRules)) {
    errors.push({ field: "/rules", code: "invalid_array", message: t("invalidPolicy") });
    return { values: { defaultAction: formDefaultAction, rules: [] }, errors };
  }
  const ruleItems = Array.isArray(rawRules) ? rawRules : [];

  const draftRules: FormRuleDraft[] = [];
  const normalizedRules: Array<{
    domain: string;
    methods?: EgressHttpMethod[];
    action: EgressAction;
    note?: string;
  }> = [];

  ruleItems.forEach((entry, index) => {
    if (!entry || typeof entry !== "object" || Array.isArray(entry)) {
      errors.push({ field: `/rules/${index}`, code: "invalid_object", message: t("invalidPolicy") });
      return;
    }
    const obj = entry as Record<string, unknown>;
    const rawDomain = typeof obj.domain === "string" ? obj.domain : "";
    const rawNote = typeof obj.note === "string" ? obj.note : "";
    const rawAction = obj.action;
    const rawMethods = obj.methods;

    const validAction = rawAction === "allow" || rawAction === "ask" || rawAction === "deny";
    const draftMethods = Array.isArray(rawMethods)
      ? rawMethods.filter((m): m is string => typeof m === "string")
      : [];
    draftRules.push({
      domain: rawDomain,
      methods: draftMethods,
      action: validAction ? rawAction : "deny",
      note: rawNote,
    });

    let rowValid = true;
    const trimmedDomain = rawDomain.trim();
    let normalizedDomain = "";
    if (!trimmedDomain) {
      errors.push({ field: `/rules/${index}/domain`, code: "required", message: t("domainRequired") });
      rowValid = false;
    } else {
      try {
        normalizedDomain = normalizeEgressDomainPattern(trimmedDomain);
      } catch {
        errors.push({ field: `/rules/${index}/domain`, code: "invalid_format", message: t("invalidDomain") });
        rowValid = false;
      }
    }

    if (!validAction) {
      errors.push({ field: `/rules/${index}/action`, code: "invalid_option", message: t("invalidAction") });
      rowValid = false;
    }

    let parsedMethods: EgressHttpMethod[] | undefined;
    if (rawMethods !== undefined) {
      if (!Array.isArray(rawMethods)) {
        errors.push({ field: `/rules/${index}/methods`, code: "invalid_array", message: t("invalidMethods") });
        rowValid = false;
      } else {
        const checked: EgressHttpMethod[] = [];
        for (const item of rawMethods) {
          if (typeof item !== "string" || !VALID_METHODS.has(item)) {
            errors.push({ field: `/rules/${index}/methods`, code: "invalid_option", message: t("invalidMethods") });
            rowValid = false;
            break;
          }
          checked.push(item as EgressHttpMethod);
        }
        if (checked.length > 0) parsedMethods = checked;
      }
    }

    if (obj.note !== undefined && typeof obj.note !== "string") {
      errors.push({ field: `/rules/${index}/note`, code: "invalid_format", message: t("invalidPolicy") });
      rowValid = false;
    }
    const trimmedNote = rawNote.trim();
    if (trimmedNote.length > 200) {
      errors.push({ field: `/rules/${index}/note`, code: "value_too_long", message: t("noteTooLong") });
      rowValid = false;
    }

    if (rowValid && validAction) {
      normalizedRules.push({
        domain: normalizedDomain,
        ...(parsedMethods ? { methods: parsedMethods } : {}),
        action: rawAction,
        ...(trimmedNote ? { note: trimmedNote } : {}),
      });
    }
  });

  const values: EgressPolicyDraftValues = { defaultAction: formDefaultAction, rules: draftRules };
  if (errors.length > 0) {
    return { values, errors };
  }

  const parsed = domainEgressPolicySchema.safeParse({
    defaultAction: payloadDefaultAction,
    rules: normalizedRules,
  });
  if (!parsed.success) {
    return {
      values,
      errors: zodIssuesToFieldErrors(parsed.error.issues, { locale }),
    };
  }
  return { values, payload: parsed.data, errors: [] };
}

function toPolicySummaryRecord(snapshot: EgressPolicySnapshot, locale?: string): PanelRecord {
  const t = (key: string, params?: Record<string, unknown>) =>
    tForLocale(locale, `panels.sandboxEgress.${key}`, params);
  const { deployment } = snapshot;

  return {
    primaryKey: POLICY_PRIMARY_KEY,
    className: SANDBOX_EGRESS_POLICY,
    label: t("title"),
    fieldLabels: {
      enabled: t("fields.deploymentEnabled"),
      locked: t("fields.deploymentLocked"),
      deploymentDefault: t("fields.deploymentDefault"),
      allowPrivateNetworks: t("fields.allowPrivateNetworks"),
      retentionDays: t("fields.retentionDays"),
      approvalTimeoutSeconds: t("fields.approvalTimeoutSeconds"),
    },
    fields: {
      enabled: {
        kind: "tag",
        label: deployment.enabled ? t("status.enabled") : t("status.disabled"),
        tone: deployment.enabled ? "success" : "danger",
      },
      locked: {
        kind: "tag",
        label: deployment.locked ? t("status.locked") : t("status.unlocked"),
        tone: deployment.locked ? "warning" : "info",
      },
      deploymentDefault: {
        kind: "tag",
        label: actionLabel(deployment.defaultAction, locale),
        tone: actionTone(deployment.defaultAction),
      },
      allowPrivateNetworks: {
        kind: "tag",
        label: deployment.allowPrivateNetworks ? t("status.allowed") : t("status.blocked"),
        tone: deployment.allowPrivateNetworks ? "warning" : "info",
      },
      retentionDays: t("values.days", { count: deployment.retentionDays }),
      approvalTimeoutSeconds: t("values.seconds", { count: deployment.approvalTimeoutSeconds }),
    },
    outputs: {
      enabled: deployment.enabled,
      locked: deployment.locked,
      defaultAction: deployment.defaultAction,
      allowPrivateNetworks: deployment.allowPrivateNetworks,
      retentionDays: deployment.retentionDays,
      deploymentRuleCount: deployment.rules.length,
    },
  };
}

function toDeploymentRuleRecord(rule: EgressRule, index: number, locale?: string): PanelRecord {
  const t = (key: string) => tForLocale(locale, `panels.sandboxEgress.${key}`);
  return {
    primaryKey: `dep-${index}`,
    className: SANDBOX_EGRESS_POLICY,
    label: rule.domain,
    fieldLabels: {
      domain: t("fields.domain"),
      methods: t("fields.methods"),
      action: t("fields.action"),
      note: t("fields.note"),
    },
    fields: {
      domain: rule.domain,
      methods: methodsLabel(rule.methods, locale),
      action: {
        kind: "tag",
        label: actionLabel(rule.action, locale),
        tone: actionTone(rule.action),
      },
      note: rule.note ?? "",
    },
  };
}

function buildPolicyFormDescription(
  snapshot: EgressPolicySnapshot,
  inputs: FormInputs,
  locale?: string,
): PanelFormDescription {
  const t = (key: string) => tForLocale(locale, `panels.sandboxEgress.${key}`);
  const base = toInitialFormValues(snapshot);
  const raw: Record<string, unknown> = inputs.values
    ? { defaultAction: base.defaultAction, rules: base.rules, ...inputs.values }
    : { defaultAction: base.defaultAction, rules: base.rules };
  const evaluated = parseEgressPolicyDraft(raw, locale);
  const disabledByDeployment = !snapshot.deployment.enabled;
  const readOnlyReason = disabledByDeployment ? t("notices.deploymentDisabled") : undefined;

  const methodOptions = EGRESS_HTTP_METHODS.map((method) => formOption(method, method));

  const fields: PanelFormField[] = [
    {
      path: "/defaultAction",
      label: t("fields.domainDefaultAction"),
      help: t("fields.domainDefaultActionHelp"),
      required: true,
      readOnly: disabledByDeployment,
      ...(readOnlyReason ? { readOnlyReason } : {}),
      valueSchema: cachedZodToRuntimeJsonSchema(z.enum(["inherit", "ask", "deny"])),
      control: {
        kind: "select",
        presentation: "radio",
        options: [
          formOption("inherit", t("defaultOptions.inherit")),
          formOption("ask", t("defaultOptions.ask")),
          formOption("deny", t("defaultOptions.deny")),
        ],
      },
    },
    {
      path: "/rules",
      label: t("fields.domainRules"),
      help: snapshot.deployment.locked ? t("fields.domainRulesLockedHelp") : t("fields.domainRulesHelp"),
      required: false,
      readOnly: disabledByDeployment,
      ...(readOnlyReason ? { readOnlyReason } : {}),
      valueSchema: cachedZodToRuntimeJsonSchema(z.array(formRuleRowSchema)),
      control: {
        kind: "object-array",
        presentation: "cards",
        columns: 2,
        reorderable: false,
        addLabel: t("fields.addRule"),
        emptyText: t("fields.emptyRules"),
        defaultItem: { domain: "", methods: [], action: "allow", note: "" },
        itemFields: [
          {
            path: "/domain",
            label: t("fields.domain"),
            help: t("fields.domainHelp"),
            required: true,
            readOnly: disabledByDeployment,
            valueSchema: cachedZodToRuntimeJsonSchema(z.string().trim().min(1)),
            control: { kind: "text", placeholder: "api.example.com / 10.100.31.0/24" },
          },
          {
            path: "/action",
            label: t("fields.action"),
            required: true,
            readOnly: disabledByDeployment,
            valueSchema: cachedZodToRuntimeJsonSchema(z.enum(["allow", "ask", "deny"])),
            control: {
              kind: "select",
              options: [
                formOption("allow", actionLabel("allow", locale)),
                formOption("ask", actionLabel("ask", locale)),
                formOption("deny", actionLabel("deny", locale)),
              ],
            },
          },
          {
            path: "/methods",
            label: t("fields.methods"),
            help: t("fields.methodsHelp"),
            required: false,
            readOnly: disabledByDeployment,
            valueSchema: cachedZodToRuntimeJsonSchema(z.array(z.string())),
            control: {
              kind: "select",
              multiple: true,
              clearable: true,
              placeholder: t("allMethods"),
              options: methodOptions,
            },
          },
          {
            path: "/note",
            label: t("fields.note"),
            required: false,
            readOnly: disabledByDeployment,
            valueSchema: cachedZodToRuntimeJsonSchema(z.string().max(200)),
            control: {
              kind: "text",
              maxLength: 200,
              placeholder: t("fields.notePlaceholder"),
            },
          },
        ],
      },
    },
  ];

  return {
    values: evaluated.values as unknown as Record<string, RuntimeJsonValue>,
    fields,
    errors: inputs.values ? evaluated.errors : [],
    save: {
      operation: SAVE_SANDBOX_EGRESS_POLICY,
      method: "POST",
      path: "/api/panel-operations",
      bodySchema: cachedZodToRuntimeJsonSchema(egressPolicyFormValuesSchema),
    },
  };
}

function recordFieldLabels(locale?: string): Record<string, string> {
  const t = (key: string) => tForLocale(locale, `panels.sandboxEgress.recordFields.${key}`);
  return {
    createdAt: t("createdAt"),
    sourceKind: t("sourceKind"),
    caller: t("caller"),
    method: t("method"),
    target: t("target"),
    path: t("path"),
    decision: t("decision"),
    decisionSource: t("decisionSource"),
    matchedRule: t("matchedRule"),
    actor: t("actor"),
    approver: t("approver"),
    statusCode: t("statusCode"),
    durationMs: t("durationMs"),
    errorCode: t("errorCode"),
    sessionId: t("sessionId"),
    runId: t("runId"),
  };
}

function toEgressRecordPanelRow(
  record: EgressRecord,
  userNames: Map<string, string>,
  locale?: string,
): PanelRecord {
  const t = (key: string) => tForLocale(locale, `panels.sandboxEgress.${key}`);
  const actorLabel = record.actorUserId
    ? (userNames.get(record.actorUserId) ?? record.actorUserId)
    : "—";
  const approverLabel = record.approverUserId
    ? (userNames.get(record.approverUserId) ?? record.approverUserId)
    : "—";
  const defaultPort = record.scheme === "https" ? 443 : 80;
  const displayHost = record.host.includes(":") ? `[${record.host}]` : record.host;
  const target =
    record.port === defaultPort
      ? `${record.scheme}://${displayHost}`
      : `${record.scheme}://${displayHost}:${record.port}`;
  const callerParts = [record.callerKind, record.callerName ?? record.callerId].filter(Boolean);

  return {
    primaryKey: record.id,
    className: SANDBOX_EGRESS_RECORD,
    label: record.path ? `${record.method} ${displayHost}${record.path}` : `${record.method} ${displayHost}`,
    subtitle: `${t(`sourceKinds.${record.sourceKind}`)} · ${t(`decisionSources.${record.decisionSource}`)}`,
    fieldLabels: recordFieldLabels(locale),
    fields: {
      createdAt: record.createdAt,
      sourceKind: {
        kind: "tag",
        label: t(`sourceKinds.${record.sourceKind}`),
        tone: record.sourceKind === "agent_session" ? "info" : "warning",
      },
      caller: callerParts.length > 0 ? callerParts.join(" / ") : "—",
      method: record.method,
      target,
      path: record.path || "—",
      decision: {
        kind: "tag",
        label: t(`decisions.${record.decision}`),
        tone: record.decision === "allow" ? "success" : "danger",
      },
      decisionSource: t(`decisionSources.${record.decisionSource}`),
      matchedRule: record.matchedRule ?? "—",
      actor: actorLabel,
      approver: approverLabel,
      statusCode: record.statusCode === null ? "—" : String(record.statusCode),
      durationMs: `${record.durationMs} ms`,
      errorCode: record.errorCode ?? "—",
      sessionId: record.sessionId ?? "—",
      runId: record.runId ?? "—",
    },
  };
}

function collectRecordUserIds(records: readonly EgressRecord[]): string[] {
  const ids = new Set<string>();
  for (const record of records) {
    if (record.actorUserId) ids.add(record.actorUserId);
    if (record.approverUserId) ids.add(record.approverUserId);
  }
  return [...ids];
}

function policyFormApprovalCall({ selection }: RegisteredDataReadContext) {
  return {
    type: SANDBOX_EGRESS_POLICY,
    name: selection.method,
    parameters: selection.primaryKey === undefined ? {} : { primaryKey: selection.primaryKey },
  };
}

function egressRecordReadRegistration(method: "query" | "record"): RegisteredDataReadRegistration {
  return {
    typeId: SANDBOX_EGRESS_RECORD,
    method,
    plan(context) {
      const locale = context.credentials.locale;
      const parsedQuery = method === "query" ? recordQueryInputSchema.parse(context.params) : null;
      const parsedPrimaryKey = method === "record"
        ? runtimeIdSchema.safeParse(context.selection.primaryKey)
        : null;
      if (parsedPrimaryKey && !parsedPrimaryKey.success) {
        throw new HttpError(400, "Invalid egress record ID", "INVALID_REQUEST");
      }

      return {
        reads: [{ call: defaultRegisteredJavaCall(context) }],
        async present(results) {
          // Authorize the current request via Java before touching agent-runtime egress audit data.
          egressReadApproval.parse(readyPayload(results[0]).payload);
          const runtime = createRuntime(context.owner);

          let items: EgressRecord[];
          let total: number;
          let page = 1;
          let pageSize = 20;

          if (parsedQuery) {
            pageSize = parsedQuery.page?.size ?? parsedQuery.size ?? 20;
            page = parsedQuery.page?.number
              ?? (parsedQuery.cursor === undefined ? 1 : Math.floor(Number(parsedQuery.cursor) / pageSize) + 1);
            const result = await runtime.egressRecords({
              decision: parsedQuery.decision && parsedQuery.decision !== "all" ? parsedQuery.decision : undefined,
              sourceKind: parsedQuery.sourceKind && parsedQuery.sourceKind !== "all" ? parsedQuery.sourceKind : undefined,
              method: parsedQuery.method && parsedQuery.method !== "all" ? parsedQuery.method : undefined,
              host: parsedQuery.keyword?.trim() || undefined,
              page,
              pageSize,
            });
            items = result.items;
            total = result.total;
            page = result.page;
            pageSize = result.pageSize;
          } else {
            items = [await runtime.egressRecord(parsedPrimaryKey!.data)];
            total = 1;
          }

          const userIds = collectRecordUserIds(items);
          const userNames = userIds.length
            ? new Map(
                (await readPrincipalDirectory(context.credentials, { kind: "member", ids: userIds }))
                  .options.map(({ id, name }) => [id, name] as const),
              )
            : new Map<string, string>();

          if (parsedQuery) {
            const offset = (page - 1) * pageSize;
            return {
              rows: items.map((item) => toEgressRecordPanelRow(item, userNames, locale)),
              ...(offset + items.length < total ? { nextCursor: String(offset + pageSize) } : {}),
              total,
            } satisfies PanelRecordQuery;
          }
          const found = items[0];
          if (!found) throw new HttpError(404, "Egress record not found", "NOT_FOUND");
          return toEgressRecordPanelRow(found, userNames, locale);
        },
      };
    },
  };
}

export const sandboxEgressDataReadRegistrations: RegisteredDataReadRegistration[] = [
  localReadRegistration(SANDBOX_EGRESS_POLICY, "record", {
    readJavaFacts: true,
    async read(owner, _ranges, facts, credentials) {
      egressReadApproval.parse(facts);
      const snapshot = await createRuntime(owner).egressPolicy();
      return toPolicySummaryRecord(snapshot, credentials.locale);
    },
  }),
  localReadRegistration(SANDBOX_EGRESS_POLICY, "deploymentRules", {
    readJavaFacts: true,
    async read(owner, _ranges, facts, credentials) {
      egressReadApproval.parse(facts);
      const snapshot = await createRuntime(owner).egressPolicy();
      return snapshot.deployment.rules.map((rule, index) =>
        toDeploymentRuleRecord(rule, index, credentials.locale),
      );
    },
  }),
  localReadRegistration(SANDBOX_EGRESS_POLICY, "form", {
    readJavaFacts: true,
    async read(owner, _ranges, facts, credentials, _key, params) {
      egressReadApproval.parse(facts);
      const snapshot = await createRuntime(owner).egressPolicy();
      return buildPolicyFormDescription(snapshot, params as FormInputs, credentials.locale);
    },
  }, policyFormApprovalCall),
  egressRecordReadRegistration("query"),
  egressRecordReadRegistration("record"),
];

function savePolicyRefusal(
  error: HttpError,
  host: PanelOperationHost,
): Extract<SinglePanelOperationOutcome, { kind: "refusal" }> {
  if (error.status === 400 || error.code === "INVALID_EGRESS_POLICY") {
    return {
      kind: "refusal",
      code: "INVALID_EGRESS_POLICY",
      message: error.message || tForLocale(host.locale, "panels.sandboxEgress.errors.invalidPolicy"),
    };
  }
  throw error;
}

function mergeSubmittedPolicyUpdate(
  base: EgressPolicyDraftValues,
  values: Record<string, unknown>,
  submittedFields?: readonly string[],
): Record<string, unknown> {
  if (submittedFields === undefined) return values;
  const merged: Record<string, unknown> = {
    defaultAction: base.defaultAction,
    rules: base.rules,
  };
  if (submittedFields.includes("/defaultAction")) merged.defaultAction = values.defaultAction;
  if (submittedFields.some((field) => field === "/rules" || field.startsWith("/rules/"))) {
    merged.rules = values.rules;
  }
  return merged;
}

export const sandboxEgressOperations: readonly PanelServerOperation[] = [
  {
    handlerRef: SAVE_SANDBOX_EGRESS_POLICY,
    binding: { kind: "PlatformObjectType", id: SANDBOX_EGRESS_POLICY },
    labelKey: "panels.sandboxEgress.operations.save",
    kind: "form.save",
    effect: "write",
    batch: false,
    targetType: SANDBOX_EGRESS_POLICY,
    targetSchema: policyTargetSchema,
    managementPermissions: [workbenchManagement.settingsEgressChange.id],
    inputSchema: saveInputSchema,
    resultSchema: savedPolicyResultSchema,
    draftInput: defaultDraftInput,
    execute(host, _target, input) {
      return runWithHttpRefusal(async () => {
        const { owner, credentials } = host.executor;
        await assertManagement(workbenchManagement.settingsEgressChange, owner, credentials);
        const parsedInput = saveInputSchema.parse(input);
        const runtime = createRuntime(owner);
        const values = parsedInput.submittedFields === undefined
          ? parsedInput.values
          : mergeSubmittedPolicyUpdate(
              toInitialFormValues(await runtime.egressPolicy()),
              parsedInput.values,
              parsedInput.submittedFields,
            );
        const evaluated = parseEgressPolicyDraft(values, host.locale);
        if (!evaluated.payload || evaluated.errors.length > 0) {
          return {
            kind: "refusal",
            code: "INVALID_EGRESS_POLICY",
            message:
              evaluated.errors[0]?.message
              ?? tForLocale(host.locale, "panels.sandboxEgress.errors.invalidPolicy"),
            errors: evaluated.errors,
          };
        }
        await runtime.saveEgressPolicy(evaluated.payload);
        const target = { objectType: SANDBOX_EGRESS_POLICY, primaryKey: POLICY_PRIMARY_KEY };
        return {
          kind: "success",
          data: { id: POLICY_PRIMARY_KEY },
          affected: { objects: [target], objectTypes: [SANDBOX_EGRESS_POLICY] },
        };
      }, (error) => savePolicyRefusal(error, host));
    },
  },
];

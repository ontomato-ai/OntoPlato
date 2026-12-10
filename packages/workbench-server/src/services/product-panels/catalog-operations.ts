import { changeProductObjectGrantSchema } from "@ontomato/contracts/object-policy-access";
import { initialPublicationAccessSchema } from "@ontomato/contracts/object-publication";
import { randomUUID } from "node:crypto";
import { z } from "zod";
import { runtimeJsonObjectSchema, type RuntimeJsonValue } from "@ontomato/contracts/agent-runtime-values";
import { panelFormTargetSchema, panelObjectIdentitySchema } from "@ontomato/contracts/panel-manifest";
import {
  panelFormObjectAllFields, panelFormSaveInputSchema,
  type PanelFormDescription, type PanelFormField,
} from "@ontomato/contracts/panel-projection";
import {
  changeProductDomainGrantRequestSchema,
  productGrantChangeResponseSchema,
} from "@ontomato/contracts/product-governance";
import {
  METRIC_CHART_COMPONENT, copyProductCurrentRequestSchema, deleteProductCurrentQuerySchema, deleteProductCurrentResponseSchema,
  deleteProductPanelQuerySchema, deleteProductPanelResponseSchema, productCurrentIdParamsSchema,
  registerProductPanelRequestSchema, registerProductProjectionRequestSchema,
} from "@ontomato/contracts/product-panels";
import { parseDashboardCardPrimaryKey } from "@ontomato/contracts/dashboard";
import { APPLICATION, APPLICATION_PANEL_USE, DASHBOARD_CARD, OBJECT_TYPE, PRODUCT_PANEL, PRODUCT_PROJECTION, RESET_HOME_PANEL, SET_HOME_PANEL } from "@ontomato/contracts/platform-object-types";
import { saveHomePanel } from "../platform-home/service";
import { dashboardChartSources } from "../dashboard/chart-sources";
import { createChartProjectionService } from "./chart-sources";
import { HttpError } from "../../utils/errors";
import { BackendResponseError } from "../../utils/backend-client";
import { zodIssuesToFieldErrors } from "../../utils/zod-field-errors";
import { createLogger } from "../../logging/logger";
import { tForLocale } from "../../i18n";
import {
  changeCurrentProductDomainGrant, changeCurrentProductGrant, copyCurrentProduct, currentProductUsedBy, deleteCurrentProduct, readCataloguePanel,
  readCataloguePanelInRanges,
} from "./catalog";
import { readCurrentPanel, readCurrentPanelLabel, readCurrentProjection, requireCurrentProduct, saveCurrentPanel, saveCurrentProjection } from "./current";
import { applySubmittedFields } from "./submitted-form-values";
import { createProductPanelReadAdapter, createProductProjectionReadAdapter } from "./catalog-reads";
import { ownerEnvelopeSchema, ownerWriteFailure } from "./data-query-operations";
import { readyPayload } from "./registered-data-read";
import type { PanelOperationAffected } from "@ontomato/contracts/panel-operations";
import { applicationOperationText } from "./application-operation-text";
import type {
  PanelImpactInspector, PanelOperationAvailability, PanelOperationHost, PanelRecordTarget, PanelWriteServerOperation,
  SinglePanelOperationOutcome,
} from "./server-operations";

const savedId = productCurrentIdParamsSchema;
const noData = z.object({}).strict();
const chartMetadata = registerProductProjectionRequestSchema.options[1].omit({ revision: true }).strip();
type OutcomeData = Record<string, RuntimeJsonValue>;

/** The fields of the form the values came from, as its owner declares them. */
type FormFields = () => Promise<PanelFormDescription["fields"]>;

/** Values a caller sent that do not fit; `write` answers in the reader's language and logs the issues. */
class InputRefusal extends Error {
  constructor(readonly issues: z.ZodIssue[], readonly fields?: FormFields, readonly input?: unknown) { super("The input does not fit"); }
}

/** The operation's own request: a misfit is the caller's mistake, said generally. */
function writeInput<T>(schema: z.ZodType<T, z.ZodTypeDef, unknown>, input: unknown): T {
  const result = schema.safeParse(input);
  if (!result.success) throw new InputRefusal(result.error.issues);
  return result.data;
}

/** Form values: a misfit is named at the form field holding it, so the form shows it there and opens its section. */
function formValues<T>(schema: z.ZodType<T, z.ZodTypeDef, unknown>, input: unknown, fields: FormFields): T {
  const result = schema.safeParse(input);
  if (!result.success) throw new InputRefusal(result.error.issues, fields, input);
  return result.data;
}

const pointer = (path: readonly (string | number)[]) =>
  path.map(part => "/" + String(part).replaceAll("~", "~0").replaceAll("/", "~1")).join("");
const segments = (path: string) => path.split("/").slice(1).map(part => part.replaceAll("~1", "/").replaceAll("~0", "~"));

/** Each declared field's path as segments; an array row is "*". Includes every variant branch of object controls. */
export function fieldPatterns(fields: readonly PanelFormField[], prefix: string[] = []): string[][] {
  return fields.flatMap(field => {
    const path = [...prefix, ...segments(field.path)];
    const { control } = field;
    if (control.kind === "object") return [path, ...fieldPatterns(panelFormObjectAllFields(control), path)];
    if (control.kind === "object-array") return [path, ...fieldPatterns(control.itemFields, [...path, "*"])];
    return [path];
  });
}

/** The deepest declared field that holds the value at `path`. */
function holdingField(patterns: readonly string[][], path: readonly (string | number)[]) {
  const parts = path.map(String);
  const holds = (pattern: readonly string[]) => pattern.length <= parts.length
    && pattern.every((part, index) => part === "*" ? /^\d+$/.test(parts[index]!) : part === parts[index]);
  const deepest = patterns.filter(holds).sort((left, right) => right.length - left.length)[0];
  return deepest && pointer(parts.slice(0, deepest.length));
}

async function inputRefusal({ issues, fields, input }: InputRefusal, locale?: string): Promise<Extract<SinglePanelOperationOutcome, { kind: "refusal" }>> {
  logger.warn("A product catalog write was refused for values that do not fit", { issues: JSON.stringify(issues).slice(0, 4096) });
  const refused = { kind: "refusal" as const, code: "INVALID_REQUEST", message: tForLocale(locale, "panels.productCatalog.inputInvalid") };
  if (!fields) return refused;
  const patterns = fieldPatterns(await fields().catch(() => []));
  const errors = zodIssuesToFieldErrors(issues, { locale, input, fieldFor: (path) => holdingField(patterns, path) });
  return errors.length ? { ...refused, message: errors[0]!.message, errors } : refused;
}

const logger = createLogger("product-catalog-operations");

/**
 * A Java owner's refusal keeps the fields it names, at the panel form's own paths. A refusal body that cannot be read as
 * the owner's refusal is reported as such, with the raw body logged, rather than passing for an ordinary refusal.
 */
function ownerRefusal(error: BackendResponseError, locale?: string): Extract<SinglePanelOperationOutcome, { kind: "refusal" }> {
  const plain = { kind: "refusal" as const, code: error.code ?? "PRODUCT_WRITE_REFUSED", message: error.message };
  let body: unknown;
  try { body = JSON.parse(error.detail); } catch { return unreadable(error, locale); }
  if (typeof body !== "object" || body === null) return unreadable(error, locale);
  if (!("errors" in body)) return plain;
  const envelope = ownerEnvelopeSchema.safeParse({ ...body, success: false });
  if (!envelope.success) return unreadable(error, locale);
  try {
    const outcome = ownerWriteFailure(envelope.data, "PRODUCT_WRITE_REFUSED", error.message);
    if (outcome.kind !== "refusal") return unreadable(error, locale);
    if (!outcome.errors) return outcome;
    // The owner names a field under its form values (/values/...); the panel form addresses the field itself.
    const errors = outcome.errors.map(item => ({ ...item, field: item.field.replace(/^\/values(?=\/)/, "") }));
    return { ...outcome, errors };
  } catch {
    return unreadable(error, locale);
  }
}

function unreadable(error: BackendResponseError, locale?: string): Extract<SinglePanelOperationOutcome, { kind: "refusal" }> {
  logger.warn("An application owner refused a write with a body that is not its refusal", {
    status: error.status, code: error.code, message: error.message, body: error.detail.slice(0, 4096),
  });
  // The reader is told in their language; what the owner sent stays in the log.
  return { kind: "refusal", code: "OWNER_REFUSAL_UNREADABLE", message: tForLocale(locale, "panels.productCatalog.ownerRefusalUnreadable") };
}

type WriteResult = { primaryKey: string; data: OutcomeData; created?: boolean; message?: string; affected?: PanelOperationAffected };

async function write(type: string, run: () => Promise<WriteResult>, locale?: string): Promise<SinglePanelOperationOutcome> {
  try {
    const { primaryKey, data, created, message, affected } = await run();
    const identity = { objectType: type, primaryKey };
    return {
      kind: "success", data,
      ...(message && { message }),
      ...(created && { created: identity }),
      affected: affected ?? { objects: [identity], objectTypes: [type] },
    };
  } catch (error) {
    if (error instanceof InputRefusal) return await inputRefusal(error, locale);
    if (error instanceof BackendResponseError && error.status >= 400 && error.status < 500) return ownerRefusal(error, locale);
    if (error instanceof HttpError && error.status >= 400 && error.status < 500) {
      return {
        kind: "refusal",
        code: error.code ?? "PRODUCT_WRITE_REFUSED",
        message: error.message,
        ...(error.code === "PANEL_PORT_MISMATCH" && {
          errors: [{ field: "/manifest/members", code: "invalid_format" as const, message: error.message }],
        }),
      };
    }
    throw error;
  }
}

function deleteProductImpact(kind: "panel" | "projection", collection: string): PanelImpactInspector {
  return {
    handlerRef: `${collection}.delete.inspect-impact`,
    async inspect({ locale, initiator: { owner, credentials } }, calls) {
      const { objectType, primaryKey } = calls[0]!.target as PanelRecordTarget;
      const label = kind === "panel"
        ? await readCurrentPanelLabel(owner, credentials, primaryKey)
        : (await readCurrentProjection(owner, credentials, primaryKey)).name;
      const usage = await currentProductUsedBy(owner, credentials, kind, primaryKey);
      const word = (key: string, params: Record<string, string | number>) =>
        tForLocale(locale ?? credentials.locale, `panels.productCatalog.${key}`, params);
      const objects = usage.panels.map(({ id, name }) => ({ target: { objectType: PRODUCT_PANEL, primaryKey: id }, label: name }));
      if ("applicationEntries" in usage) {
        for (const entry of usage.applicationEntries) {
          objects.push({
            target: { objectType: APPLICATION_PANEL_USE, primaryKey: entry.entryId },
            label: `${entry.applicationName} (${entry.path})`,
          });
        }
        for (const frame of usage.applicationFrames) {
          objects.push({
            target: { objectType: APPLICATION, primaryKey: frame.applicationId },
            label: word("usedBy.frame", { application: frame.applicationName }),
          });
        }
        for (const className of usage.classNames) {
          objects.push({ target: { objectType: OBJECT_TYPE, primaryKey: className }, label: className });
        }
      }
      const total = objects.length + usage.hiddenCount;
      if (!total) {
        return {
          objects: [{ target: { objectType, primaryKey }, label }],
          total: 1,
          summary: word(`${kind}.deleteImpact`, { name: label }),
        };
      }
      const summary = word(`${kind}.deleteInUse`, { name: label });
      return {
        objects,
        total,
        summary: usage.hiddenCount ? `${summary} ${word("deleteHiddenReferences", { count: usage.hiddenCount })}` : summary,
      };
    },
  };
}

export function panelDeleteRefusal(
  result: Awaited<ReturnType<typeof readCataloguePanel>> | undefined, locale?: string,
) {
  if (!result) return { reason: applicationOperationText(locale, "panels.productCatalog.application.availabilityUnavailable") };
  const { panel, unavailable } = result;
  if (unavailable ? unavailable.revision !== undefined : panel.editable) return;
  return { reason: applicationOperationText(locale, "panels.productCatalog.application.readOnly") };
}

type PanelRanges = Parameters<typeof readCataloguePanelInRanges>[2];

/** A panel deletes for whoever may edit it, judged on the stored panel within the reader's panel ranges. */
const panelDeletion: PanelOperationAvailability<PanelRanges, Awaited<ReturnType<typeof readCataloguePanelInRanges>>> = {
  shared: {
    reads: [{ visibleKinds: [{ kind: "PANEL", verbs: ["VIEW", "EDIT"] }] }],
    facts: ([result]) => {
      const { VIEW, EDIT } = readyPayload(result!).visibility!.PANEL!;
      return { VIEW: VIEW!, EDIT: EDIT! };
    },
  },
  local: (targets, { owner }, ranges) =>
    Promise.all(targets.map(target => readCataloguePanelInRanges(owner.domainId, target!.primaryKey, ranges))),
  refuse: ({ facts, locale }) => panelDeleteRefusal(facts, locale),
};

function productOperations(kind: "panel" | "projection", type: string, collection: string): PanelWriteServerOperation[] {
  const objectTarget = panelObjectIdentitySchema.extend({ kind: z.literal("object"), objectType: z.literal(type) });
  const { revision: updateRevision } = deleteProductCurrentQuerySchema.shape;
  const save: PanelWriteServerOperation = {
    handlerRef: `${type}.save`,
    binding: { kind: "PlatformObjectType", id: type },
    labelKey: "panels.productCatalog.save",
    kind: "form.save",
    effect: "write",
    batch: false,
    targetType: type,
    targetSchema: z.discriminatedUnion("kind", [objectTarget, panelFormTargetSchema.options[1]]),
    inputSchema: panelFormSaveInputSchema,
    resultSchema: savedId,
    draftInput: input => panelFormSaveInputSchema.parse(input).values,

    create: true,
    async execute({ locale, executor: { owner, credentials } }, target, input) {
      return write(type, async () => {
        const { values: { id, ...submitted }, revision, submittedFields } = writeInput(panelFormSaveInputSchema, input);
        const primaryKey = target.kind === "object" ? target.primaryKey : writeInput(savedId.shape.id, target.id ?? id ?? randomUUID());
        const expectedRevision = target.kind === "draft" ? 0 : writeInput(updateRevision, revision);
        let values = submitted;
        if (target.kind === "object" && submittedFields !== undefined) {
          const { definition } = await requireCurrentProduct(owner, credentials, kind, primaryKey, "edit");
          if (!submittedFields.length) return { primaryKey, data: { id: primaryKey } };
          const current = kind === "projection" && definition.componentId === METRIC_CHART_COMPONENT
            ? chartMetadata.parse(definition) : runtimeJsonObjectSchema.parse(definition);
          values = applySubmittedFields(current, submitted, submittedFields);
        }

        const reads = kind === "projection"
          ? createProductProjectionReadAdapter(owner, credentials) : createProductPanelReadAdapter(owner, credentials);
        const fields = async () => (await (target.kind === "object"
          ? reads.form(primaryKey, { values })
          : reads.presentCreateForm({ values }))).fields;
        if (kind === "projection") {
          if (target.kind === "draft" && values.componentId === METRIC_CHART_COMPONENT) {
            const templateData = values.data && typeof values.data === "object"
              ? (values.data as Record<string, unknown>).template
              : undefined;
            const sourceObject = templateData && typeof templateData === "object"
              ? ((templateData as Record<string, unknown>).source as Record<string, unknown> | undefined)?.object
              : undefined;
            const literal = sourceObject && typeof sourceObject === "object"
              ? (sourceObject as Record<string, unknown>).literal as Record<string, unknown> | undefined
              : undefined;
            if (!literal || literal.className !== DASHBOARD_CARD || typeof literal.primaryKey !== "string") {
              throw new HttpError(400, "Select a dashboard chart card to register a chart projection", "INVALID_REQUEST");
            }
            const sourceCard = parseDashboardCardPrimaryKey(literal.primaryKey);
            const chartService = createChartProjectionService(dashboardChartSources);
            const publication = initialPublicationAccessSchema.optional().parse(values.publicationAccess);
            const registered = await chartService.register(owner, credentials, sourceCard, publication);
            const desiredName = typeof values.name === "string" && values.name.trim() ? values.name.trim() : registered.name;
            const desiredDescription = typeof values.description === "string" ? values.description : registered.description;
            if (registered.editable && (desiredName !== registered.name || desiredDescription !== registered.description)) {
              await saveCurrentProjection(owner, credentials, registered.id, {
                name: desiredName,
                description: desiredDescription,
                visibility: registered.visibility,
                componentId: METRIC_CHART_COMPONENT,
                revision: registered.revision,
              });
            }
            return { primaryKey: registered.id, data: { id: registered.id }, created: true };
          }
          await saveCurrentProjection(owner, credentials, primaryKey,
            formValues(registerProductProjectionRequestSchema, { ...values, revision: expectedRevision }, fields));
        } else {
          const { revision: parsedRevision, publicationAccess, ...definition } = formValues(registerProductPanelRequestSchema, {
            ...values, revision: expectedRevision,
          }, fields);
          await saveCurrentPanel(owner, credentials, primaryKey, definition, parsedRevision, publicationAccess);
        }
        return { primaryKey, data: { id: primaryKey }, created: target.kind === "draft" };
      }, locale ?? credentials.locale);
    },
  };

  function action<Input extends Record<string, unknown>>(
    name: "copy" | "delete" | "grant" | "revoke" | "share",
    inputSchema: z.ZodType<Input, z.ZodTypeDef, unknown>,
    resultSchema: z.ZodTypeAny,
    run: (actor: PanelOperationHost["executor"], primaryKey: string, input: Input) => Promise<{ primaryKey: string; data: OutcomeData }>,
    extra?: Pick<PanelWriteServerOperation, "availability" | "inspectImpact">,
  ): PanelWriteServerOperation {
    const handlerRef = `${collection}.${name}`;
    return {
      handlerRef,
      binding: { kind: "PlatformOperation", id: handlerRef },
      labelKey: `panels.productCatalog.${name}`,
      effect: "write",
      kind: "action",
      batch: false,
      targetType: type,
      targetInput: kind,
      targetSchema: objectTarget,
      inputSchema: inputSchema as z.ZodType<Input>,
      resultSchema,
      ...extra,
      async targetLabel({ initiator: { owner, credentials } }, target) {
        if (kind === "panel" && name === "delete") return readCurrentPanelLabel(owner, credentials, target.primaryKey);
        const read = kind === "panel" ? readCurrentPanel : readCurrentProjection;
        return (await read(owner, credentials, target.primaryKey)).name;
      },
      async execute({ locale, executor }, target, input) {
        return write(type, () => run(executor, writeInput(objectTarget, target).primaryKey, writeInput(inputSchema, input)),
          locale ?? executor.credentials.locale);
      },
    };
  }

  const panelCopyInputSchema = copyProductCurrentRequestSchema.extend({ template: z.boolean().optional() }).strict();
  const panelDeleteAvailability = kind === "panel" ? panelDeletion : undefined;

  return [
    save,
    action("copy", kind === "panel" ? panelCopyInputSchema : copyProductCurrentRequestSchema, savedId,
      async ({ owner, credentials }, sourceId, input) => {
        const copied = await copyCurrentProduct(owner, credentials, kind, sourceId, input);
        return { primaryKey: copied.id, data: { id: copied.id } };
      }),
    action("delete", kind === "panel" ? deleteProductPanelQuerySchema : deleteProductCurrentQuerySchema,
      kind === "panel" ? deleteProductPanelResponseSchema : deleteProductCurrentResponseSchema,
      async ({ owner, credentials }, primaryKey, { revision }) => {
        const result = await deleteCurrentProduct(owner, credentials, kind, primaryKey, revision);
        return { primaryKey, data: runtimeJsonObjectSchema.parse(result) };
      },
      { availability: panelDeleteAvailability, inspectImpact: deleteProductImpact(kind, collection) }),
    ...(["grant", "revoke"] as const).map(name => action(name, changeProductObjectGrantSchema.omit({ remove: true }), noData,
      async ({ owner, credentials }, primaryKey, input) => {
        await changeCurrentProductGrant(owner, credentials, kind, primaryKey, { ...input, remove: name === "revoke" });
        return { primaryKey, data: {} };
      })),
    action("share", changeProductDomainGrantRequestSchema,
      productGrantChangeResponseSchema,
      async ({ owner, credentials }, primaryKey, { shared }) => {
        const result = await changeCurrentProductDomainGrant(owner, credentials, kind, primaryKey, shared);
        return { primaryKey, data: runtimeJsonObjectSchema.parse(result) };
      }),
  ];
}

const panelHomeTarget = z.object({
  kind: z.literal("object"),
  objectType: z.literal(PRODUCT_PANEL),
  primaryKey: z.string().min(1),
}).strict();

const panelHomeOperations: readonly PanelWriteServerOperation[] = [
  {
    handlerRef: SET_HOME_PANEL,
    binding: { kind: "PlatformOperation", id: SET_HOME_PANEL },
    labelKey: "panels.productCatalog.panel.setAsHome",
    kind: "action",
    effect: "write",
    batch: false,
    targetType: PRODUCT_PANEL,
    targetInput: "panel",
    targetSchema: panelHomeTarget,
    inputSchema: noData,
    resultSchema: z.object({ homePanelId: z.string().min(1) }).strict(),
    async targetLabel(host, { primaryKey }) {
      try {
        const panel = await readCurrentPanel(host.initiator.owner, host.initiator.credentials, primaryKey);
        return panel.name || panel.id;
      } catch {
        return primaryKey;
      }
    },
    done(host, name) {
      return tForLocale(host.locale, "panels.productCatalog.panel.setAsHomeDone", { name });
    },
    async execute({ locale, executor }, target) {
      return write(PRODUCT_PANEL, async () => {
        const { primaryKey } = writeInput(panelHomeTarget, target);
        await saveHomePanel(executor.owner, executor.credentials, primaryKey);
        return { primaryKey, data: { homePanelId: primaryKey } };
      }, locale ?? executor.credentials.locale);
    },
  },
  {
    handlerRef: RESET_HOME_PANEL,
    binding: { kind: "PlatformOperation", id: RESET_HOME_PANEL },
    labelKey: "panels.productCatalog.panel.resetHome",
    kind: "action",
    effect: "write",
    batch: false,
    targetType: PRODUCT_PANEL,
    targetSchema: z.null(),
    inputSchema: noData,
    resultSchema: z.object({ homePanelId: z.null() }).strict(),
    async execute(host: PanelOperationHost) {
      const { locale, executor } = host;
      return write(PRODUCT_PANEL, async () => {
        await saveHomePanel(executor.owner, executor.credentials, null);
        return { primaryKey: "default", data: { homePanelId: null } };
      }, locale ?? executor.credentials.locale);
    },
  },
];

export const productCatalogServerOperations: readonly PanelWriteServerOperation[] = [
  ...productOperations("projection", PRODUCT_PROJECTION, "productProjections"),
  ...productOperations("panel", PRODUCT_PANEL, "productPanels"),
  ...panelHomeOperations,
];

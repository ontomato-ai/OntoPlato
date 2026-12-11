import { z } from "zod";
import { panelOwnerReceiptSchema } from "@ontomato/contracts/panel-agent";
import { panelFormSaveInputSchema } from "@ontomato/contracts/panel-projection";
import { APPLICATION } from "@ontomato/contracts/platform-object-types";
import {
  applicationPanelReferencesRequestSchema, applicationPanelUseSchema, productCurrentIdParamsSchema,
} from "@ontomato/contracts/product-panels";
import type { AssistantCredentials } from "../../platform/agent-runtime/runtime";
import { AuthFailedError, BackendResponseError } from "../../utils/backend-client";
import { HttpError } from "../../utils/errors";
import { readInitialEntryCandidates } from "../governance/policy-access";
import { productGovernanceServiceHeaders } from "../product-governance/service-authentication";
import { applicationOperationText } from "./application-operation-text";
import { validateApplicationPanelReferences } from "./current";
import { ownerReadPost, requestOwnerPost } from "./data-query-operations";
import type { DeclaredWriteOutcome } from "./declared-operation-executor";
import { defaultDraftInput, formTargetSchema, selectedTargetSchema, targetIdentity } from "./local-operations";
import type { PanelOwnerReceipt } from "./owner-operation";
import type {
  PanelOperationHost, PanelOperationTarget, PanelRecordTarget, PanelWriteServerOperation,
} from "./server-operations";

type ApplicationWriteName = "save" | "addEntry" | "updateEntry" | "deleteEntry";

const applicationIdSchema = productCurrentIdParamsSchema.shape.id;
const savedApplicationIdSchema = productCurrentIdParamsSchema;
const savedApplicationReceiptDataSchema = z.object({
  id: applicationIdSchema,
  createdId: applicationIdSchema.optional(),
}).passthrough();
const emptyResultSchema = z.object({}).strict();
const labelResponseSchema = z.object({ label: z.string().min(1) });
const addEntryInputSchema = z.object({ entry: applicationPanelUseSchema }).strict();
const updateEntryInputSchema = z.object({ entryId: applicationIdSchema, entry: applicationPanelUseSchema }).strict();
const deleteEntryInputSchema = z.object({ entryId: applicationIdSchema }).strict();

const completedReceiptSchema = z.object({
  kind: z.literal("completed"),
  receipt: panelOwnerReceiptSchema,
});

const prepareResponseSchema = z.discriminatedUnion("kind", [
  completedReceiptSchema,
  z.object({
    kind: z.literal("needsValidation"),
    applicationId: z.string().min(1),
    createOnly: z.boolean(),
    registration: z.record(z.unknown()),
    references: z.record(z.unknown()),
  }),
]);

export function applicationTargetLabel(operationName: "addEntry" | "updateEntry" | "deleteEntry" | "delete") {
  return async (host: PanelOperationHost, target: PanelRecordTarget, input?: Record<string, unknown>) => {
    const data = await ownerReadPost({
      request: (path, init) => {
        const headers = new Headers(init.headers);
        headers.set("Accept-Language", host.locale ?? "en");
        return host.request(path, { ...init, headers }, "initiator");
      },
    }, `/platform/applications/panel-operation/${operationName}/label`, { target, input: input ?? {} }, {
      httpErrors: "ownerRead",
      code: "APPLICATION_NOT_FOUND",
      unavailable: applicationOperationText(host.locale, "panels.productCatalog.application.availabilityUnavailable"),
    });
    return labelResponseSchema.parse(data).label;
  };
}

function parseRefusalBody(detail: string, allowCompletedEnvelope: boolean): PanelOwnerReceipt | undefined {
  let body: unknown;
  try {
    body = JSON.parse(detail);
  } catch (error) {
    if (!(error instanceof SyntaxError)) throw error;
    return undefined;
  }
  if (allowCompletedEnvelope) {
    const completed = completedReceiptSchema.safeParse(body);
    if (completed.success && completed.data.receipt.kind === "refusal") return completed.data.receipt;
  }
  const receipt = panelOwnerReceiptSchema.safeParse(body);
  if (receipt.success && receipt.data.kind === "refusal") return receipt.data;
  return undefined;
}

function operationPath(operationName: ApplicationWriteName, stage: "prepare" | "commit"): string {
  return `/internal/platform/applications/panel-operation/${operationName}/${stage}`;
}

function applicationReceiptOutcome(
  operationName: ApplicationWriteName,
  target: PanelOperationTarget,
  receipt: PanelOwnerReceipt,
): DeclaredWriteOutcome {
  if (receipt.kind !== "success") {
    const acknowledgement = receipt.savedFields && Object.keys(receipt.savedFields).length > 0;
    if (acknowledgement && target.kind === "object") {
      return {
        ...receipt,
        affected: {
          objects: [{ objectType: target.objectType, primaryKey: target.primaryKey }],
          objectTypes: [APPLICATION],
        },
      };
    }
    return receipt;
  }
  if (operationName === "save") {
    const { id, createdId } = savedApplicationReceiptDataSchema.parse(receipt.data);
    return {
      kind: "success",
      data: savedApplicationIdSchema.parse({ id }),
      ...(createdId && { created: { objectType: APPLICATION, primaryKey: createdId } }),
      ...(receipt.message !== undefined && { message: receipt.message }),
      affected: {
        objects: [{ objectType: APPLICATION, primaryKey: id }],
        objectTypes: [APPLICATION],
      },
    };
  }
  emptyResultSchema.parse(receipt.data);
  return {
    kind: "success",
    data: {},
    ...(receipt.message !== undefined && { message: receipt.message }),
    affected: {
      objects: [targetIdentity(target as PanelRecordTarget)],
      objectTypes: [APPLICATION],
    },
  };
}

async function readNonOkStage(
  response: Response,
  allowCompletedEnvelope: boolean,
  operationName: ApplicationWriteName,
  target: PanelOperationTarget,
): Promise<DeclaredWriteOutcome> {
  // A read error leaves the write uncertain. Only a complete, structured non-401 4xx refusal receipt is a refusal.
  const detail = await response.text();
  if (response.status === 401) {
    throw new AuthFailedError("Authentication failed", 401, detail, response.headers);
  }
  if (response.status < 400 || response.status >= 500) {
    throw new BackendResponseError(response.status, detail, response.headers);
  }
  const refusal = parseRefusalBody(detail, allowCompletedEnvelope);
  if (!refusal) {
    throw new BackendResponseError(response.status, detail, response.headers);
  }
  return applicationReceiptOutcome(operationName, target, refusal);
}

async function executeApplicationWrite(
  operationName: ApplicationWriteName,
  host: PanelOperationHost,
  target: PanelOperationTarget,
  input: Record<string, unknown>,
): Promise<DeclaredWriteOutcome> {
  const locale = host.locale ?? host.executor?.credentials.locale;
  const headers = productGovernanceServiceHeaders();

  const prepareResponse = await requestOwnerPost(host, operationPath(operationName, "prepare"), { target, input }, { headers });
  if (!prepareResponse.ok) {
    return readNonOkStage(prepareResponse, true, operationName, target);
  }
  const prepared = prepareResponseSchema.parse(await prepareResponse.json());

  if (prepared.kind === "completed") {
    return applicationReceiptOutcome(operationName, target, prepared.receipt);
  }

  const credentials: AssistantCredentials = locale
    ? { ...host.executor.credentials, locale }
    : host.executor.credentials;
  const { domainId } = host.executor.owner;
  let parsedReferences: z.infer<typeof applicationPanelReferencesRequestSchema>;
  try {
    const checked = applicationPanelReferencesRequestSchema.safeParse(prepared.references);
    if (!checked.success) {
      const issue = checked.error.issues[0]!;
      const field = issue.path.length ? `field '${issue.path.join(".")}'` : "request body";
      throw new HttpError(400, `Application registration, ${field} – ${issue.message}`, "INVALID_REQUEST");
    }
    parsedReferences = checked.data;
    if (parsedReferences.domainId !== domainId || parsedReferences.applicationId !== prepared.applicationId) {
      throw new HttpError(502, "Prepared registration belongs to a different application or domain", "APPLICATION_REGISTRATION_MISMATCH");
    }
    await validateApplicationPanelReferences({ ...parsedReferences, registrant: credentials }, locale);
  } catch (error) {
    if (error instanceof HttpError && error.code === "PAGE_DEFAULT_AGENT_UNAVAILABLE") {
      const useId = (error.details as { useId?: string } | undefined)?.useId;
      const panelUses = Array.isArray(prepared.registration.panelUses)
        ? (prepared.registration.panelUses as Array<{ id?: unknown }>)
        : [];
      const index = useId === undefined ? -1 : panelUses.findIndex(entry => entry.id === useId);
      return {
        kind: "refusal",
        code: "PAGE_DEFAULT_AGENT_UNAVAILABLE",
        message: error.message,
        ...(index >= 0 && {
          errors: [{ field: `/panelUses/${index}/defaultAgent`, code: "target_unavailable", message: error.message }],
        }),
      };
    }
    if (error instanceof HttpError && error.status >= 400 && error.status < 500 && error.status !== 401) {
      return {
        kind: "refusal",
        code: error.code ?? (error.status === 403 ? "FORBIDDEN" : "PRODUCT_WRITE_REFUSED"),
        message: error.message,
      };
    }
    throw error;
  }

  const candidates = parsedReferences.initialOpenEntries?.length
    ? await readInitialEntryCandidates(domainId, parsedReferences.initialOpenEntries, locale)
    : [];

  const commitResponse = await requestOwnerPost(
    host,
    operationPath(operationName, "commit"),
    {
      applicationId: prepared.applicationId,
      createOnly: prepared.createOnly,
      registration: prepared.registration,
      validation: {
        references: prepared.references,
        candidates,
      },
    },
    { headers },
  );
  if (!commitResponse.ok) {
    return readNonOkStage(commitResponse, false, operationName, target);
  }
  const receipt = panelOwnerReceiptSchema.parse(await commitResponse.json());
  return applicationReceiptOutcome(operationName, target, receipt);
}

function entryAction(
  name: "addEntry" | "updateEntry" | "deleteEntry",
  inputSchema: z.ZodType<Record<string, unknown>>,
): PanelWriteServerOperation {
  const id = `applications.${name}`;
  return {
    handlerRef: id,
    binding: { kind: "PlatformOperation", id },
    labelKey: `panels.productCatalog.applicationOperation.${name}`,
    kind: "action",
    effect: "write",
    batch: false,
    targetType: APPLICATION,
    targetInput: "application",
    targetSchema: selectedTargetSchema(APPLICATION),
    targetLabel: applicationTargetLabel(name),
    inputSchema,
    resultSchema: emptyResultSchema,
    execute(host, target, input) {
      return executeApplicationWrite(name, host, target, input);
    },
  };
}

export const applicationWriteOperations: readonly PanelWriteServerOperation[] = [
  {
    handlerRef: `${APPLICATION}.save`,
    binding: { kind: "PlatformObjectType", id: APPLICATION },
    labelKey: "panels.productCatalog.applicationOperation.save",
    kind: "form.save",
    effect: "write",
    batch: false,
    create: true,
    targetType: APPLICATION,
    targetSchema: formTargetSchema(APPLICATION),
    managementPermissions: ["applications.save"],
    inputSchema: panelFormSaveInputSchema,
    resultSchema: savedApplicationIdSchema,
    draftInput: defaultDraftInput,
    execute(host, target, input) {
      return executeApplicationWrite("save", host, target, input);
    },
  },
  entryAction("addEntry", addEntryInputSchema),
  entryAction("updateEntry", updateEntryInputSchema),
  entryAction("deleteEntry", deleteEntryInputSchema),
];

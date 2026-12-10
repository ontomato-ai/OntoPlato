import { z } from "zod";
import { panelOwnerReceiptSchema } from "@ontomato/contracts/panel-agent";
import { APPLICATION } from "@ontomato/contracts/platform-object-types";
import { applicationPanelReferencesRequestSchema } from "@ontomato/contracts/product-panels";
import { config } from "../../config/application";
import { tForLocale } from "../../i18n";
import type { AssistantCredentials } from "../../platform/agent-runtime/runtime";
import { BackendResponseError, backendPost } from "../../utils/backend-client";
import { HttpError } from "../../utils/errors";
import { readInitialEntryCandidates } from "../governance/policy-access";
import { productDefinitionOwnerHeaders } from "../product-governance/service-authentication";
import { validateApplicationPanelReferences } from "./current";
import { ownerReceiptOutcome, type DeclaredWriteOutcome, type SpecialWrite } from "./declared-operation-executor";
import type { BoundOperation, PanelOwnerReceipt } from "./owner-operation";
import type { PanelOperationHost, PanelOperationTarget } from "./server-operations";

const OPERATION_NAMES: Readonly<Record<string, "save" | "addEntry" | "updateEntry" | "deleteEntry">> = {
  [`${APPLICATION}.save`]: "save",
  "applications.addEntry": "addEntry",
  "applications.updateEntry": "updateEntry",
  "applications.deleteEntry": "deleteEntry",
};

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

function unreadableRefusal(locale?: string): Extract<DeclaredWriteOutcome, { kind: "refusal" }> {
  return {
    kind: "refusal",
    code: "OWNER_REFUSAL_UNREADABLE",
    message: tForLocale(locale, "panels.productCatalog.ownerRefusalUnreadable"),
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

function operationUrl(operationName: string, stage: "prepare" | "commit"): string {
  return `${config.dataQuery.baseUrl}/internal/platform/applications/panel-operation/${operationName}/${stage}`;
}

export const applicationPanelWriteOperation: SpecialWrite = {
  async executeOperation(
    operation: BoundOperation,
    host: PanelOperationHost,
    target: PanelOperationTarget | null,
    input: Record<string, unknown>,
  ): Promise<DeclaredWriteOutcome> {
    const operationName = OPERATION_NAMES[operation.id];
    if (!operationName) throw new Error(`Unsupported application panel write operation: ${operation.id}`);

    const locale = host.locale ?? host.executor.credentials.locale;
    const credentials: AssistantCredentials = locale
      ? { ...host.executor.credentials, locale }
      : host.executor.credentials;
    const headers = productDefinitionOwnerHeaders(credentials);

    let prepared: z.infer<typeof prepareResponseSchema>;
    try {
      const response = await backendPost(
        `application-panel-operation-${operationName}-prepare`,
        operationUrl(operationName, "prepare"),
        { target, input },
        { headers, retries: 1 },
      );
      prepared = prepareResponseSchema.parse(JSON.parse(response.text));
    } catch (error) {
      if (error instanceof BackendResponseError && error.status >= 400 && error.status < 500) {
        const refusal = parseRefusalBody(error.detail, true);
        return refusal ? ownerReceiptOutcome(operation, host, target, input, refusal) : unreadableRefusal(locale);
      }
      throw error;
    }

    if (prepared.kind === "completed") {
      return ownerReceiptOutcome(operation, host, target, input, prepared.receipt);
    }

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

    try {
      const response = await backendPost(
        `application-panel-operation-${operationName}-commit`,
        operationUrl(operationName, "commit"),
        {
          applicationId: prepared.applicationId,
          createOnly: prepared.createOnly,
          registration: prepared.registration,
          validation: {
            references: prepared.references,
            candidates,
          },
        },
        { headers, retries: 1 },
      );
      const receipt = panelOwnerReceiptSchema.parse(JSON.parse(response.text));
      return ownerReceiptOutcome(operation, host, target, input, receipt);
    } catch (error) {
      if (error instanceof BackendResponseError && error.status >= 400 && error.status < 500) {
        const refusal = parseRefusalBody(error.detail, false);
        return refusal ? ownerReceiptOutcome(operation, host, target, input, refusal) : unreadableRefusal(locale);
      }
      throw error;
    }
  },
};

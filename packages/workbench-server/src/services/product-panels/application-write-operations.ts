import { z } from "zod";
import { panelOwnerReceiptSchema } from "@ontomato/contracts/panel-agent";
import { APPLICATION } from "@ontomato/contracts/platform-object-types";
import { applicationPanelReferencesRequestSchema } from "@ontomato/contracts/product-panels";
import { tForLocale } from "../../i18n";
import type { AssistantCredentials } from "../../platform/agent-runtime/runtime";
import { AuthFailedError, BackendResponseError } from "../../utils/backend-client";
import { HttpError } from "../../utils/errors";
import { readInitialEntryCandidates } from "../governance/policy-access";
import { productGovernanceServiceHeaders } from "../product-governance/service-authentication";
import { validateApplicationPanelReferences } from "./current";
import { requestOwnerPost } from "./data-query-operations";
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

function operationPath(operationName: string, stage: "prepare" | "commit"): string {
  return `/internal/platform/applications/panel-operation/${operationName}/${stage}`;
}

async function readNonOkStage(
  response: Response,
  allowCompletedEnvelope: boolean,
  operation: BoundOperation,
  host: PanelOperationHost,
  target: PanelOperationTarget | null,
  input: Record<string, unknown>,
  locale?: string,
): Promise<DeclaredWriteOutcome> {
  // A read error leaves the write uncertain. Only a complete non-401 4xx can be a refusal.
  const detail = await response.text();
  if (response.status === 401) {
    throw new AuthFailedError("Authentication failed", 401, detail, response.headers);
  }
  if (response.status < 400 || response.status >= 500) {
    throw new BackendResponseError(response.status, detail, response.headers);
  }
  const refusal = parseRefusalBody(detail, allowCompletedEnvelope);
  return refusal ? ownerReceiptOutcome(operation, host, target, input, refusal) : unreadableRefusal(locale);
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

    const locale = host.locale ?? host.executor?.credentials.locale;
    const headers = productGovernanceServiceHeaders();

    const prepareResponse = await requestOwnerPost(host, operationPath(operationName, "prepare"), { target, input }, { headers });
    if (!prepareResponse.ok) {
      return readNonOkStage(prepareResponse, true, operation, host, target, input, locale);
    }
    const prepared = prepareResponseSchema.parse(await prepareResponse.json());

    if (prepared.kind === "completed") {
      return ownerReceiptOutcome(operation, host, target, input, prepared.receipt);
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
      return readNonOkStage(commitResponse, false, operation, host, target, input, locale);
    }
    const receipt = panelOwnerReceiptSchema.parse(await commitResponse.json());
    return ownerReceiptOutcome(operation, host, target, input, receipt);
  },
};

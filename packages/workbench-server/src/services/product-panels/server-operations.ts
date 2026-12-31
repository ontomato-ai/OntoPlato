import { revokeApplicationShareLinkOperation } from "../applications/share-management-panel";
import type { z } from "zod";
import type { PanelDownloadFile } from "@ontomato/contracts/panel-download";
import type { PanelAgentRunRef, PanelHumanOperationIntent, PanelOperationOutcome } from "@ontomato/contracts/panel-agent";
import type { PanelFormTarget, PanelOperationCall } from "@ontomato/contracts/panel-manifest";
import type { PanelRecord } from "@ontomato/contracts/panel-projection";
import {
  describePanelOperationFromDeclaration, panelOperationDeclarationSchema, type PanelOperationDeclaration,
  type PanelOperationTargetTypes, type PanelOwnerOperationDescriptor, type PanelReadOperationResult, type PanelReadOperationSectionDeclaration,
  type panelBatchInvocationSchema, type panelOperationImpactSchema, type panelReadOperationCallSchema,
  type panelReadOperationJsonResultSchema, type panelSingleInvocationSchema,
} from "@ontomato/contracts/panel-operations";
import type { RuntimeJsonValue } from "@ontomato/contracts/agent-runtime-values";
import { isPlatformFormSaveOperation } from "@ontomato/contracts/platform-object-types";
import { panelUploadInputTokens, type PanelUploadDeclaration } from "@ontomato/contracts/panel-upload";
import type { JavaPanelReadResult } from "./java-panel-reads";
import type { RegisteredDataReadItem } from "./registered-data-read";
import type { AssistantSkillView } from "../assistant/skills";
import type { AssistantOwner } from "../assistant/store";
import type { AssistantCredentials } from "../../platform/agent-runtime/runtime";
import type { OntologyElementRef } from "@ontomato/contracts/product-panels";
import { externalMcpOperations } from "../mcp/external-mcp-panel";
import { sandboxEgressOperations } from "../admin/sandbox-egress-panel";
import { feedbackExportOperations } from "../admin/feedback-export-operation";
import { agentDefinitionOperations } from "../assistant/definition-operation-owner";
import { objectDetailOperations } from "./object-detail-operation-owner";
import { agentSessionOperations } from "../assistant/session-operation-owner";
import { platformHomeOperations } from "../platform-home/panel-operations";
import { ownerOperationCatalog } from "./owner-operation-catalog";
import { deletePublishedApplicationOperation } from "./application-delete-operation";
import { applicationWriteOperations } from "./application-write-operations";
import { declaredServerOperation } from "./declared-operation-executor";
import { catalogTextFor, type BoundOperation, type OperationOwner } from "./owner-operation";
import { governanceCompositeReadOperations } from "../governance/composite-operation-reads";
import { governanceCompositeWriteOperations } from "../governance/object-permission-reads";
import { diagnosisOperations } from "../ops-diagnosis/panel-operations";
import { caseSetOperations } from "../ops-diagnosis/case-sets-panel";
import { marketPanelOperations } from "../market/panel-capability";
import { builderProjectOperations } from "../app-builder/project-operations";
import { personalBoardOperations } from "../personal-board/operations";
import { skillOperations } from "../skills/panel-operation-owner";
import { gewuOperations } from "../gewu/operations";
import { dataSyncOperations } from "../data-sync/operations";
import { productCatalogOperations } from "./product-catalog-operation-owner";
import { HttpError } from "../../utils/errors";
import { cachedZodToJsonSchema, cachedZodToRuntimeJsonSchema, deepFreeze } from "../../utils/zod-json-schema";
import { tForLocale } from "../../i18n";

export type PanelOperationTarget = PanelFormTarget;
export type SinglePanelOperationOutcome = Exclude<PanelOperationOutcome, { kind: "batch" }>;
export type PanelRecordTarget = Extract<PanelOperationTarget, { kind: "object" }>;
export type PanelOperationInvocation = z.infer<typeof panelSingleInvocationSchema> | z.infer<typeof panelBatchInvocationSchema>;
export type PanelBatchCalls = z.infer<typeof panelBatchInvocationSchema>["calls"];
export interface PanelImpactInspector {
  handlerRef: string;
  /**
   * What the calls affect, or null when this call needs no confirmation. A declared file input arrives as the staged
   * `PanelUploadedFile`. For a single call, `basis` names the owner facts the confirmation shows; the intent keeps it and
   * `execute` receives it back, so the owner can compare them with the facts at execution time. A single call's `option`
   * is answered by the person confirming, and `execute` receives the answer after the basis.
   */
  inspect(host: PanelOperationHost, calls: readonly PanelOperationCall[]): Promise<PanelOwnerImpact | null>;
}
export type PanelOwnerImpact = z.infer<typeof panelOperationImpactSchema> & {
  basis?: RuntimeJsonValue;
  // Server-only decision for a direct human action. Never part of the public impact or call input.
  directHumanAction?: true;
};
export interface PanelOperationActor {
  owner: AssistantOwner;
  credentials: AssistantCredentials;
}
export interface PanelOperationHost {
  initiator: PanelOperationActor;
  executor: PanelOperationActor;
  skillView?: AssistantSkillView;
  locale?: string;
  location?: { protocol: string; headers: Record<string, unknown> };
  requestWorkbench(path: string, init: NonNullable<Parameters<typeof fetch>[1]>): Promise<Response>;
  request(path: string, init: NonNullable<Parameters<typeof fetch>[1]>, as?: "initiator"): Promise<Response>;
}

/** A record an operation's availability is decided for, or null for an operation without a target. */
export type PanelOperationAvailabilityTarget = PanelRecordTarget | null;
export type PanelOperationRefusal = NonNullable<PanelOwnerOperationDescriptor["unavailable"]>;

/** Who an operation's availability facts are read for. */
export interface PanelOperationFactsContext {
  owner: AssistantOwner;
  credentials: AssistantCredentials;
  locale?: string;
}

/** Java read items and what their results give: the shape a registered data read has too. */
export interface PanelOperationFactsRead<Facts> {
  reads: readonly RegisteredDataReadItem[];
  facts(results: readonly JavaPanelReadResult[]): Facts | Promise<Facts>;
}

/**
 * Whether an operation can act and why not, declared once. The platform reads the facts for the targets a binding
 * gives (fixed, selected, a list input, each row), within the formal page's second read or in one direct read elsewhere,
 * and applies `refuse`, the operation's only copy of the rule.
 */
export interface PanelOperationAvailability<Shared = unknown, Facts = unknown> {
  /** Facts that do not depend on the target, such as a management gate or visibility ranges. */
  shared?: PanelOperationFactsRead<Shared>;
  /**
   * Facts that need Java read items per target, planned for the distinct targets and given one per target in order.
   * The items may be built from Node's own stores, never from page parameters. A row binding on a formal page can only
   * use them through `row` or facts its list carries back, because the rows are unknown when the read is planned.
   */
  read?(targets: readonly PanelOperationAvailabilityTarget[], context: PanelOperationFactsContext):
    PanelOperationFactsRead<readonly Facts[]> | Promise<PanelOperationFactsRead<readonly Facts[]>>;
  /** Facts from Node's own stores alone, one per target in order, for an operation without per-target Java reads. */
  local?(targets: readonly PanelOperationAvailabilityTarget[], context: PanelOperationFactsContext, shared: Shared):
    readonly Facts[] | Promise<readonly Facts[]>;
  /** The same per-target facts as every row of the target's record type already carries them. */
  row?(row: PanelRecord): Facts;
  /** The rule: why the operation cannot act on this target with these bound parameters, or nothing. */
  refuse(input: {
    shared: Shared;
    facts: Facts;
    target: PanelOperationAvailabilityTarget;
    params: Readonly<Record<string, unknown>>;
    locale?: string;
  }): PanelOperationRefusal | undefined;
}

/**
 * An input schema (and optional dynamic upload slots) derived from owner facts and the reader they are read for, so an
 * owner can offer the reader's own domain's choices in the language the reader reads.
 */
export interface PanelOperationInputForm {
  reads: readonly RegisteredDataReadItem[];
  readsForTarget?(target: PanelRecordTarget): readonly RegisteredDataReadItem[];
  schema(results: readonly JavaPanelReadResult[], reader: PanelOperationFactsContext): PanelOwnerOperationDescriptor["inputSchema"];
  uploads?(results: readonly JavaPanelReadResult[]): PanelOwnerOperationDescriptor["uploads"];
  uploadMaxTotalBytes?(results: readonly JavaPanelReadResult[]): PanelOwnerOperationDescriptor["uploadMaxTotalBytes"];
}
interface OperationInputDescription {
  declared?: BoundOperation;
  managementPermissions?: readonly string[];
  secretFields?: readonly string[];
  describeLocalInputSchema?(locale?: string, context?: PanelOperationFactsContext): PanelOwnerOperationDescriptor["inputSchema"];
  /** The input schema as owner facts give it; the platform reads them with the operation's availability. */
  inputForm?: PanelOperationInputForm;
}
interface ServerOperation extends OperationInputDescription {
  handlerRef: string;
  binding: OntologyElementRef;
  labelKey?: string;
  effect: "write";
  /** The owner allows this operation from an admitted candidate panel. */
  candidatePreview?: true;
  inspectImpact?: PanelImpactInspector;
  /**
   * The operation's own confirmation metadata is authoritative: when it reports no impact or
   * confirmation, dispatch without the generic per-session confirmation prompt.
   */
  confirmationPolicy?: "metadata";
  /**
   * Optional owner normalization when preparing an intent (e.g. freezing the latest committed
   * revision into the call so later confirmation executes the exact snapshot the user approved).
   */
  prepareCall?(
    host: PanelOperationHost,
    call: PanelOperationCall,
    context: { readonly agentRun?: PanelAgentRunRef },
  ): Promise<PanelOperationCall>;
  /**
   * Optional agent-confirmation description (target label and/or summary) without altering human direct-click
   * confirmation gating via `inspectImpact`.
   */
  describeConfirmation?(
    host: PanelOperationHost,
    call: PanelOperationCall,
  ): Promise<{ readonly target?: string; readonly summary?: string } | null>;
  /**
   * Optional rule declaring which pending agent-page intents for the same owner are superseded when this call
   * succeeds (e.g. completing a publish in the drawer settles pending chat publish confirmations for the same app).
   */
  supersedesPending?(
    host: PanelOperationHost,
    call: PanelOperationCall,
    outcome: PanelOperationOutcome,
    source: PanelHumanOperationIntent["source"],
  ): {
    readonly handlerRef: string;
    readonly matchInputValues: Readonly<Record<string, unknown>>;
    readonly code: string;
    readonly message: string;
  } | null;
  /** Whether the operation can act, in one declaration; absent means always available. */
  availability?: PanelOperationAvailability;
  inputSchema: z.ZodType<Record<string, unknown>>;
  resultSchema: z.ZodTypeAny;
  projectResult?(data: Record<string, RuntimeJsonValue>, view: AssistantSkillView): Record<string, RuntimeJsonValue>;
}
/** The input was checked against `inputSchema`. */
type TargetTypeConstraint =
  | { targetType: string; targetTypes?: undefined }
  | { targetType?: undefined; targetTypes: PanelOperationTargetTypes };
type TargetedExecution = TargetTypeConstraint & {
  targetSchema: z.ZodType<PanelOperationTarget>;
  execute(host: PanelOperationHost, target: PanelOperationTarget, input: Record<string, unknown>, intentId: string, basis?: RuntimeJsonValue, option?: boolean): Promise<SinglePanelOperationOutcome>;
};
/** A declared upload input holds the staged `PanelUploadedFile`, which is discarded once the call succeeds. */
interface UntargetedExecution {
  targetType?: string;
  targetSchema: z.ZodType<null>;
  execute(host: PanelOperationHost, target: null, input: Record<string, unknown>, intentId: string, basis?: RuntimeJsonValue, option?: boolean): Promise<SinglePanelOperationOutcome>;
}
export type PanelWriteServerOperation = ServerOperation & (
  TargetedExecution & {
    kind: "form.save";
    batch: false;
    draftInput(input: Record<string, unknown>, target: PanelOperationTarget): Record<string, unknown>;
    create?: boolean;
  } |
  ({ kind: "action" } & (
    (TargetedExecution & {
      targetInput: string;
      targetLabel(host: PanelOperationHost, target: PanelRecordTarget, input?: Record<string, unknown>): Promise<string>;
      /**
       * The owner's sentence for one call it completed, naming what it acted on by the target's `targetLabel`
       * ("Function “Refund” deleted"), in the host's language. The platform reads the name before the call runs (a delete
       * leaves nothing to read after) and gives the sentence as the success's message, for the reader and an agent.
       */
      done?(host: PanelOperationHost, name: string): string;
    } & (
      { batch: false; uploads?: readonly PanelUploadDeclaration[] } |
      { batch: true; uploads?: undefined; executeBatch(host: PanelOperationHost, calls: readonly PanelBatchCalls[number][], intentId: string): Promise<PanelOperationOutcome> }
    )) |
    UntargetedExecution & {
      /** An action that acts on no selected object, such as creating one from a file. */
      targetInput?: undefined;
      targetLabel?: undefined;
      done?: undefined;
      batch: false;
      /** The inputs that accept files the person stages before the call. */
      uploads?: readonly PanelUploadDeclaration[];
    }
  ))
);

type ReadCall = z.infer<typeof panelReadOperationCallSchema>;
type ReadTarget = Extract<PanelOwnerOperationDescriptor["target"], { source: "input" | "none" }> | { source: "draft" };
type ReadResult = z.infer<typeof panelReadOperationJsonResultSchema> | ({ kind: "file" } & PanelDownloadFile);

export interface PanelReadServerOperation extends OperationInputDescription {
  uploads?: readonly PanelUploadDeclaration[];
  handlerRef: string;
  binding: OntologyElementRef;
  labelKey?: string;
  kind: "action";
  effect: "read";
  batch: false;
  target: ReadTarget;
  targetType?: string;
  targetSchema: z.ZodType<ReadCall["target"]>;
  inputSchema: z.ZodType<ReadCall["input"]>;
  resultSchema: z.ZodType<PanelReadOperationResult>;
  describeResultSections?: (locale?: string) =>
    Promise<readonly PanelReadOperationSectionDeclaration[] | undefined> | readonly PanelReadOperationSectionDeclaration[] | undefined;
  /** Whether the operation can act, in one declaration; absent means always available. */
  availability?: PanelOperationAvailability;
  execute(host: PanelOperationHost, call: ReadCall): Promise<ReadResult>;
}

export type PanelServerOperation = PanelWriteServerOperation | PanelReadServerOperation;

const javaOperationOwner: OperationOwner = {
  operations: ownerOperationCatalog.operations,
  text: catalogTextFor(ownerOperationCatalog.locales),
};

const registrations: readonly PanelServerOperation[] = [
  ...javaOperationOwner.operations.map(operation =>
    declaredServerOperation(operation, javaOperationOwner)),
  ...governanceCompositeReadOperations,
  ...governanceCompositeWriteOperations,
  ...applicationWriteOperations,
  deletePublishedApplicationOperation,
  ...agentSessionOperations,
  ...agentDefinitionOperations,
  ...platformHomeOperations,
  ...builderProjectOperations,
  ...marketPanelOperations,
  revokeApplicationShareLinkOperation,
  ...personalBoardOperations,
  ...productCatalogOperations,
  ...objectDetailOperations,
  ...feedbackExportOperations,
  ...diagnosisOperations,
  ...caseSetOperations,
  ...externalMcpOperations,
  ...sandboxEgressOperations,
  ...skillOperations,
  ...dataSyncOperations,
  ...gewuOperations,
];
const jsonSchema = (schema: z.ZodTypeAny) => cachedZodToJsonSchema(schema, { effectStrategy: "input" });
const runtimeJsonSchema = (schema: z.ZodTypeAny) => cachedZodToRuntimeJsonSchema(schema, { effectStrategy: "input" });
const declarationCache = new WeakMap<PanelServerOperation, PanelOperationDeclaration>();
const operations = new Map(registrations.map(operation => {
  requirePanelOperationLabelKey(operation);
  if (panelOperationUploads(operation)?.length) operationDeclaration(operation);
  requirePlatformFormSaveAgreement(operation);
  return [operation.handlerRef, operation];
}));

function requirePlatformFormSaveAgreement(handler: PanelServerOperation) {
  if ((handler.kind === "form.save") !== isPlatformFormSaveOperation(handler.handlerRef)) {
    throw new Error(
      `Owner operation '${handler.handlerRef}' has kind '${handler.kind}', which disagrees with platformFormSaveOperations`,
    );
  }
}

function schemaHasPointer(schema: unknown, pointer: string): boolean {
  let current: unknown = schema;
  for (const token of panelUploadInputTokens(pointer)) {
    if (current === null || typeof current !== "object") return false;
    const properties = (current as { properties?: Record<string, unknown> }).properties;
    if (!properties || !Object.hasOwn(properties, token)) return false;
    current = properties[token];
  }
  return true;
}

function requireDeclaredUploadInputs(handler: PanelServerOperation) {
  const uploads = panelOperationUploads(handler);
  if (!uploads?.length) return;
  if (handler.batch)
    throw new Error(`Owner operation '${handler.handlerRef}' cannot declare an upload for a batch`);
  const rootSchema = handler.declared?.inputSchema ?? jsonSchema(handler.inputSchema);
  for (const upload of uploads) {
    if (!schemaHasPointer(rootSchema, upload.input))
      throw new Error(`Owner operation '${handler.handlerRef}' declares upload input '${upload.input}' outside its input schema`);
  }
}

/** The declared file inputs of a single action. */
export function panelOperationUploads(handler: PanelServerOperation): readonly PanelUploadDeclaration[] | undefined {
  return handler.kind === "action" && handler.uploads?.length
    ? handler.uploads
    : undefined;
}

export function operationDeclaration(handler: PanelServerOperation): PanelOperationDeclaration {
  const cached = declarationCache.get(handler);
  if (cached) return cached;
  requireDeclaredUploadInputs(handler);
  const uploads = panelOperationUploads(handler);
  const declaration = deepFreeze(panelOperationDeclarationSchema.parse({
    id: handler.handlerRef,
    kind: handler.kind,
    effect: handler.effect,
    batch: handler.batch,
    target: handler.effect === "read" && handler.target.source !== "draft" ? handler.target
      : handler.kind === "action" && handler.effect === "write"
        ? handler.targetInput === undefined ? { source: "none" } : { source: "input", input: handler.targetInput }
      : { source: "draft" },
    ...("targetTypes" in handler && handler.targetTypes && { targetTypes: handler.targetTypes }),
    inputSchema: handler.declared?.inputSchema ?? jsonSchema(handler.inputSchema),
    ...(handler.secretFields && { secretFields: handler.secretFields }),
    ...(uploads && { uploads }),
  }));
  declarationCache.set(handler, declaration);
  return declaration;
}

export function registeredPanelOperation(id: string) {
  const handler = operations.get(id);
  if (handler) return { handler, declaration: operationDeclaration(handler), targetType: handler.targetType };
}

function requirePanelOperationLabelKey(handler: PanelServerOperation) {
  if (!handler.labelKey?.trim()) throw new Error(`Owner operation '${handler.handlerRef}' must declare a labelKey`);
  return handler.labelKey;
}

export function panelServerOperationLabel(handler: PanelServerOperation, locale?: string): string {
  const key = requirePanelOperationLabelKey(handler);
  const label = handler.declared ? handler.declared.text(locale, key) : tForLocale(locale, key);
  if (!label.trim() || label === key) throw new Error(`Owner operation '${handler.handlerRef}' has no label for '${key}'`);
  return label;
}

export async function describeServerOperation(handler: PanelServerOperation, locale: string | undefined, slot?: string,
  target?: PanelOwnerOperationDescriptor["target"],
  inputSchema?: PanelOwnerOperationDescriptor["inputSchema"],
  uploads?: PanelOwnerOperationDescriptor["uploads"],
  context?: PanelOperationFactsContext,
  uploadMaxTotalBytes?: PanelOwnerOperationDescriptor["uploadMaxTotalBytes"],
) {
  if (handler.inputForm && handler.inputForm.reads.length > 0 && inputSchema === undefined)
    throw new HttpError(422, `Operation '${handler.handlerRef}' needs owner input-schema facts`, "PANEL_OPERATION_READ_UNAVAILABLE");
  return describePanelOperationFromDeclaration(operationDeclaration(handler), {
    label: panelServerOperationLabel(handler, locale), slot, target,
    inputSchema: inputSchema ?? handler.describeLocalInputSchema?.(locale, context),
    ...(uploads !== undefined && { uploads }),
    ...(uploadMaxTotalBytes !== undefined && { uploadMaxTotalBytes }),
    resultSchema: handler.declared?.resultSchema ?? runtimeJsonSchema(handler.resultSchema),
    ...(handler.effect === "read" && handler.describeResultSections && {
      resultSections: await handler.describeResultSections(locale),
    }),
    ...(handler.effect === "write" && handler.inspectImpact && { inspectImpact: { handlerRef: handler.inspectImpact.handlerRef } }),
  });
}

export function panelResultProjection(handlerRef: string) {
  const operation = operations.get(handlerRef);
  if (operation?.effect === "write") return operation.projectResult;
}

export function panelServerOperation(handlerRef: string): PanelServerOperation {
  const operation = operations.get(handlerRef);
  if (!operation) throw new HttpError(422, "This operation has no server owner client", "OPERATION_UNAVAILABLE");
  return operation;
}

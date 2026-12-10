import type { panelOwnerReceiptSchema } from "@ontomato/contracts/panel-agent";
import { getLocale, resolveLocale } from "../../i18n";
import type {
  PanelImpactInspector, PanelOperationAvailability, PanelOperationHost, PanelOperationInputForm, PanelReadServerOperation,
  PanelRecordTarget, PanelWriteServerOperation, SinglePanelOperationOutcome,
} from "./server-operations";
import type { RuntimeJsonObject, RuntimeJsonValue } from "@ontomato/contracts/agent-runtime-values";
import type { PanelOperationDeclaration, PanelReadOperationSectionDeclaration } from "@ontomato/contracts/panel-operations";
import type { HttpError } from "../../utils/errors";
import type { z } from "zod";
import type { OwnerAuthErrorPolicy } from "./data-query-operations";

/** Select an identity (or identities) from the target, submitted input or owner receipt. */
export interface AffectedIdentity {
  from: string;
  objectType?: string;
  optional?: boolean;
}

export type OwnerReadRequest = { path: string; authErrors?: OwnerAuthErrorPolicy } & (
  | { httpErrors?: "ownerRead"; failureCode: string; failureKey: string }
  | { httpErrors: "ownerCode"; failureCode?: never; failureKey?: never }
);

type MissingOwnerObject = { code: string; reasonKey: string };

type ImpactFailure = {
  failureCode?: string; failureKey?: string; failureStatus?: number; ownerRefusalCode?: boolean; authErrors?: OwnerAuthErrorPolicy;
};

export interface DeclaredOperation extends PanelOperationDeclaration {
  objectType: string;
  labelKey: string;
  requestErrorKey?: string;
  call?: { name: string; refusalCode?: string; refusal?: string; response?: "ownerReceipt" };
  candidatePreview?: true;
  targetKey?: { format: "uuid" } | { const: string } | { maxLength: number };
  targetLabelCall?: string;
  targetLabelKey?: string;
  targetErrorKey?: string;
  trimInput?: readonly string[];
  formErrorKeys?: { draft: string; existing: string };
  /** The fixed instance and owner form read that supplies the description of its values. */
  fixedForm?: { primaryKey: string; read: string };
  inputForm?: { read: string; scope: "shared" | "target" };
  localInputSchema?: RuntimeJsonObject;
  resultSchema: RuntimeJsonObject;
  resultSections?: readonly (Pick<PanelReadOperationSectionDeclaration, "id" | "kind"> & { labelKey: string })[];
  readTarget?: "none" | "optionalObject" | "optionalFormTarget";
  create?: boolean;
  formTarget?: "draft";
  /** Additional checks on a form call during intent preparation, outside its published input description. */
  formDraftCheck?: RuntimeJsonObject;
  /** A form save that a projection binds by operation ID. */
  formBinding?: "operation";
  permission: string | readonly string[];
  availability?:
    | { kind: "refusal" | "decision"; read: string }
    | { kind: "refusals"; read: string; parameters?: "primaryKeys"; primaryKeyParts?: number }
    | { kind: "owner"; plan: string }
    | { kind: "conclusions"; read: string; missing: MissingOwnerObject };
  record?:
    | (OwnerReadRequest & { method?: "POST"; body?: "call"; labelField?: string; missing?: MissingOwnerObject; allowEmptyLabel?: boolean })
    | { path: string; method: "GET"; labelField: string; errorSchema: RuntimeJsonObject };
  doneKey?: string;
  fields?: Record<string, { titleKey: string; descriptionKey?: string; format?: string }>;
  impact?: { call: string } | (ImpactFailure & (
    | ({ fromOwner: true; nullable?: boolean; whenInput?: { field: string; equals: string } } & (
      OwnerReadRequest | { path: string; httpErrors: "ownerRecord"; failureCode: string; failureKey: string }
    ))
    | {
        fromOwner?: false;
        summaryKey: string;
        dataSchema?: RuntimeJsonObject;
        path?: string;
        totalField?: string;
        list?: { field: string; emptyKey: string; separatorKey: string };
        defaults?: Record<string, number>;
        option?: { labelKey: string; checked: boolean };
      }
  ));
  request?: {
    path: string;
    transport?: "productOwner";
    body?: "input" | "call";
    prepare?: OwnerReadRequest;
    validationErrorStatus?: 400;
    dataSchema?: RuntimeJsonObject;
    targetField?: string;
    targetArrayField?: string;
    optionField?: string;
    defaults?: RuntimeJsonObject;
    inputDefaults?: RuntimeJsonObject;
    batch?: { groupBy: string | { source: "input" }; idsField: string };
    multipart?: {
      field: string;
      part: string;
      map: string;
      jsonFields: string[];
      invalidJson: { code: string; messageKey: string };
    };
    httpRefusal?: { status: 403; code: string; messageKey: string };
    job?: "reExplain";
    jobErrors?: Record<"timeout" | "failed" | "interrupted", { code: string; messageKey: string }> & {
      preferTargetFailure?: boolean;
    };
    failureCode?: string;
    failureKey?: string;
    refusalCode?: string;
    intentHeader?: "Idempotency-Key";
    response?: "ownerReceipt" | "readResult";
    httpErrors?: "ownerCode";
    unavailableOn5xx?: { code: string; messageKey: string };
    authErrors?: OwnerAuthErrorPolicy;
    /** Localized refusal for a fully received 4xx body that cannot be read as an owner refusal. */
    unreadableRefusal?: { code: string; messageKey: string };
  };
  result?: {
    value?: RuntimeJsonObject;
    valueField?: string;
    fields?: string[];
    created?: AffectedIdentity | false;
    message?: { key: string; params?: Record<string, { from: string; emptyKey?: string }> };
    removed?: AffectedIdentity[];
    removeWhen?: string;
    includeTargetType?: boolean;
    includeType?:
      | (AffectedIdentity & { objectType: string; addType?: string })
      | { from: string; objectType: string; when: true };
    messageFromList?: { field: string; key: string; parameter: string; separator: string };
    download?: { from: string; titleKey: string; summaryKey: string };
  } & (
    | { objectTypes: string[] | "affected"; objects: AffectedIdentity[]; affectedWhen?: string }
    | { objectTypes?: never; objects?: never; affectedWhen?: never }
  );
  /** The owning service supplies a composite result when it needs facts outside the Java owner. */
  special?: { implementation: string; reason: string };
}

export type OperationText = (locale: string | undefined, key: string, params?: Record<string, unknown>) => string;

export function operationTextFor(locales: Record<string, Record<string, string>>): OperationText {
  return (locale, key, params) => {
    const text = locales[locale ? resolveLocale(locale) : getLocale()][key];
    return params ? text.replace(/\{(\w+)\}/g, (_, name: string) => String(params[name])) : text;
  };
}

export type PanelOwnerReceipt = z.infer<typeof panelOwnerReceiptSchema>;
// The declaration supplies the validated target for the named write.
type RecordCall = {
  call(host: PanelOperationHost, target: PanelRecordTarget | null, input: Record<string, unknown>,
    intentId: string, confirmation?: { basis?: RuntimeJsonValue; option?: boolean },
  ): Promise<void | RuntimeJsonObject | PanelOwnerReceipt>;
}["call"];
type FormHooks = Pick<Extract<PanelWriteServerOperation, { kind: "form.save" }>,
  "prepareCall" | "describeConfirmation" | "supersedesPending" | "projectResult"> &
  Partial<Pick<Extract<PanelWriteServerOperation, { kind: "form.save" }>, "draftInput">>;
export interface OwnerOperationCalls {
  reads?: Record<string, PanelReadServerOperation["execute"]>;
  writes: Record<string, RecordCall>;
  labels: Record<string, (host: PanelOperationHost, target: PanelRecordTarget) => Promise<string>>;
  refusals?: Record<string, (error: HttpError, host: PanelOperationHost) => Extract<SinglePanelOperationOutcome, { kind: "refusal" }>>;
  impacts?: Record<string, PanelImpactInspector["inspect"]>;
  availability?: Record<string, PanelOperationAvailability>;
}

export interface OperationOwner {
  operations: readonly DeclaredOperation[];
  text: OperationText;
  calls?: OwnerOperationCalls;
  /** Native write input schemas by operation ID when the owner already validates the boundary in Zod. */
  inputSchemas?: Readonly<Record<string, z.ZodType<Record<string, unknown>>>>;
  /** Native result validators when the published JSON schema does not express the full constraint. */
  resultSchemas?: Readonly<Record<string, z.ZodTypeAny>>;
  inputForms?: Readonly<Record<string, PanelOperationInputForm>>;
  resultSections?: Readonly<Record<string, NonNullable<PanelReadServerOperation["describeResultSections"]>>>;
  formHooks?: Readonly<Record<string, FormHooks>>;
}

export type BoundOperation = DeclaredOperation & Pick<OperationOwner, "text" | "calls">;

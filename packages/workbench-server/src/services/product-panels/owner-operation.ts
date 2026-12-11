import type { panelOwnerReceiptSchema } from "@ontomato/contracts/panel-agent";
import { getDefaultLocale, getLocale, resolveLocale } from "../../i18n";
import type { PanelOperationHost, PanelRecordTarget } from "./server-operations";
import type { RuntimeJsonObject, RuntimeJsonValue } from "@ontomato/contracts/agent-runtime-values";
import type { PanelOperationDeclaration, PanelReadOperationSectionDeclaration } from "@ontomato/contracts/panel-operations";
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
  call?: { name: string; refusalCode?: string; response?: "ownerReceipt" };
  targetKey?: { format: "uuid" } | { const: string } | { maxLength: number };
  targetLabelKey?: string;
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
    | { kind: "conclusions"; read: string; missing: MissingOwnerObject };
  record?:
    | (OwnerReadRequest & { method?: "POST"; body?: "call"; labelField?: string; missing?: MissingOwnerObject; allowEmptyLabel?: boolean })
    | { path: string; method: "GET"; labelField: string; errorSchema: RuntimeJsonObject };
  doneKey?: string;
  fields?: Record<string, { titleKey: string; descriptionKey?: string; format?: string }>;
  impact?: ImpactFailure & (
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
  );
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
  };
  result?: {
    value?: RuntimeJsonObject;
    valueField?: string;
    fields?: string[];
    created?: AffectedIdentity | false;
    message?: { key: string; params?: Record<string, { from: string }> };
    removed?: AffectedIdentity[];
    removeWhen?: string;
    includeType?:
      | (AffectedIdentity & { objectType: string; addType?: string })
      | { from: string; objectType: string; when: true };
    messageFromList?: { field: string; key: string; parameter: string; separator: string };
    download?: { from: string; titleKey: string; summaryKey: string };
  } & (
    | { objectTypes: string[]; objects: AffectedIdentity[] }
    | { objectTypes?: never; objects?: never }
  );
  /** The owning service supplies a composite result when it needs facts outside the Java owner. */
  special?: { implementation: string; reason: string };
}

export type OperationText = (locale: string | undefined, key: string, params?: Record<string, unknown>) => string;

/** Reads localized text exported from the Java owner catalog, falling back to default locale, English, then the key. */
export function catalogTextFor(locales: Record<string, Record<string, string>>): OperationText {
  return (locale, key, params) => {
    const requested = locale ? resolveLocale(locale) : getLocale();
    const text = locales[requested]?.[key] ?? locales[getDefaultLocale()]?.[key] ?? locales.en?.[key];
    if (text === undefined) return key;
    return params
      ? text.replace(/\{(\w+)\}/g, (_, name: string) => (params[name] !== undefined ? String(params[name]) : `{${name}}`))
      : text;
  };
}

export type PanelOwnerReceipt = z.infer<typeof panelOwnerReceiptSchema>;
// The declaration supplies the validated target for the named composite write.
type RecordCall = {
  call(host: PanelOperationHost, target: PanelRecordTarget | null, input: Record<string, unknown>,
    intentId: string, confirmation?: { basis?: RuntimeJsonValue; option?: boolean },
  ): Promise<void | RuntimeJsonObject | PanelOwnerReceipt>;
}["call"];

export interface OwnerOperationCalls {
  writes: Record<string, RecordCall>;
}

export interface OperationOwner {
  operations: readonly DeclaredOperation[];
  text: OperationText;
  calls?: OwnerOperationCalls;
}

export type BoundOperation = DeclaredOperation & Pick<OperationOwner, "text" | "calls">;

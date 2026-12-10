import { getLocale, resolveLocale } from "../../i18n";
import type { PanelOperationAvailability, PanelOperationHost, PanelRecordTarget } from "./server-operations";
import type { RuntimeJsonObject } from "@ontomato/contracts/agent-runtime-values";
import type { PanelOperationDeclaration } from "@ontomato/contracts/panel-operations";
import type { z } from "zod";

/** Select an identity (or identities) from the target, submitted input or owner receipt. */
export interface AffectedIdentity {
  from: string;
  objectType?: string;
  optional?: boolean;
}

type MissingOwnerObject = { code: string; reasonKey: string };

type ImpactFailure = { failureCode?: string; failureKey?: string; failureStatus?: number; ownerRefusalCode?: boolean };

export interface DeclaredOperation extends PanelOperationDeclaration {
  objectType: string;
  labelKey: string;
  requestErrorKey?: string;
  call?: { name: string; refusalCode?: string };
  targetLabelCall?: string;
  targetErrorKey?: string;
  trimInput?: readonly string[];
  formErrorKeys?: { draft: string; existing: string };
  /** The fixed instance and owner form read that supplies the description of its values. */
  fixedForm?: { primaryKey: string; read: string };
  inputForm?: { read: string; scope: "shared" | "target" };
  localInputSchema?: RuntimeJsonObject;
  resultSchema: RuntimeJsonObject;
  create?: boolean;
  /** A form save that a projection binds by operation ID. */
  formBinding?: "operation";
  permission: string | readonly string[];
  availability?:
    | { kind: "refusal" | "refusals" | "decision"; read: string }
    | { kind: "owner"; plan: string }
    | { kind: "conclusions"; read: string; missing: MissingOwnerObject };
  record?: { path: string; labelField?: string; missing?: MissingOwnerObject; failureCode: string; failureKey: string };
  doneKey?: string;
  fields?: Record<string, { titleKey: string; descriptionKey?: string; format?: string }>;
  impact?: ImpactFailure & (
    | { fromOwner: true; path: string; failureCode: string; failureKey: string; whenInput?: { field: string; equals: string } }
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
    body?: "input";
    validationErrorStatus?: 400;
    dataSchema?: RuntimeJsonObject;
    targetField?: string;
    targetArrayField?: string;
    optionField?: string;
    defaults?: RuntimeJsonObject;
    inputDefaults?: RuntimeJsonObject;
    batch?: { groupBy: string; idsField: string };
    multipart?: {
      field: string;
      part: string;
      map: string;
      jsonFields: string[];
      invalidJson: { code: string; messageKey: string };
    };
    httpRefusal?: { status: 403; code: string; messageKey: string };
    job?: "reExplain";
    jobErrors?: Record<"timeout" | "failed" | "interrupted", { code: string; messageKey: string }>;
    failureCode: string;
    failureKey: string;
  };
  result?: {
    value?: RuntimeJsonObject;
    fields?: string[];
    objectTypes: string[];
    objects: AffectedIdentity[];
    removed?: AffectedIdentity[];
    removeWhen?: string;
    includeTargetType?: boolean;
    includeType?: { from: string; objectType: string; addType?: string };
    messageFromList?: { field: string; key: string; parameter: string; separator: string };
    download?: { from: string; titleKey: string; summaryKey: string };
  };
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

type RecordCall = (host: PanelOperationHost, target: PanelRecordTarget, input: RuntimeJsonObject) => Promise<void | RuntimeJsonObject>;
export interface OwnerOperationCalls {
  writes: Record<string, RecordCall>;
  labels: Record<string, (host: PanelOperationHost, target: PanelRecordTarget) => Promise<string>>;
  availability?: Record<string, PanelOperationAvailability>;
}

export interface OperationOwner {
  operations: readonly DeclaredOperation[];
  text: OperationText;
  calls?: OwnerOperationCalls;
  /** Native input schemas by operation ID when the owner already validates the boundary in Zod. */
  inputSchemas?: Readonly<Record<string, z.ZodType<RuntimeJsonObject>>>;
}

export type BoundOperation = DeclaredOperation & Pick<OperationOwner, "text" | "calls">;

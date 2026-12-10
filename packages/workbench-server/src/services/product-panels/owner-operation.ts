import type { RuntimeJsonObject } from "@ontomato/contracts/agent-runtime-values";
import type { PanelOperationDeclaration } from "@ontomato/contracts/panel-operations";

/** Select an identity (or identities) from the target, submitted input or owner receipt. */
export interface AffectedIdentity {
  from: string;
  objectType?: string;
  optional?: boolean;
}

export interface DeclaredOperation extends PanelOperationDeclaration {
  objectType: string;
  labelKey: string;
  requestErrorKey: string;
  formErrorKeys?: { draft: string; existing: string };
  resultSchema: RuntimeJsonObject;
  create?: boolean;
  permission: string | readonly string[];
  availability?: { kind: "refusal" | "refusals" | "decision"; read: string };
  record?: { path: string; failureCode: string; failureKey: string };
  doneKey?: string;
  fields?: Record<string, { titleKey: string; descriptionKey?: string; format?: string }>;
  impact?: {
    summaryKey: string;
    dataSchema?: RuntimeJsonObject;
    path?: string;
    failureCode?: string;
    failureKey?: string;
    totalField?: string;
    list?: { field: string; emptyKey: string; separatorKey: string };
    defaults?: Record<string, number>;
    failureStatus?: number;
    ownerRefusalCode?: boolean;
    option?: { labelKey: string; checked: boolean };
  };
  request?: {
    path: string;
    transport?: "productOwner";
    dataSchema?: RuntimeJsonObject;
    targetField?: string;
    optionField?: string;
    defaults?: RuntimeJsonObject;
    failureCode: string;
    failureKey: string;
  };
  result?: {
    fields?: string[];
    objectTypes: string[];
    objects: AffectedIdentity[];
    removed?: AffectedIdentity[];
    removeWhen?: string;
    includeType?: { from: string; objectType: string };
    download?: { from: string; titleKey: string; summaryKey: string };
  };
  /** The owning service supplies a composite result when it needs facts outside the Java owner. */
  special?: { implementation: string; reason: string };
}

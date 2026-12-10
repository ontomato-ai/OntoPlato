import type { AppExecutionContext } from "@ontomato/contracts/execution-context";
import type { DataAdaptersData } from "@ontomato/contracts/data-adapters";
import type { DashboardDetail, DashboardListItem } from "@ontomato/contracts/dashboard";
import {
  createActionsClient,
  createManagerRequest,
  createMetricViewsClient,
  hostSource,
  type ManagerAuthFailureStatus,
  type ManagerCredential,
  type ManagerDataFallbacks,
  type ManagerRequest,
} from "@ontomato/apps-sdk/clients";
import type { MessageKey, TextParams } from "@ontomato/platform-core/ontology-i18n";

export {
  createManagerRequest,
  hostSource,
  type ManagerAuthFailureStatus,
  type ManagerCredential,
  type ManagerDataFallbacks,
  type ManagerRequest,
};

export interface ManagerRequestContext {
  readonly transport?: (path: string, init: RequestInit, service: string) => Promise<Response>;
  /** Data engine proxy entry without a trailing slash; requests go to `${apiBase}/data-query/*`. */
  readonly apiBase: string;
  /** null means the host has cleared or not yet obtained a credential: no business request is sent and it is not treated as anonymous. */
  readonly credential: ManagerCredential | null;
  readonly executionContext?: AppExecutionContext;
  readonly locale: string;
  /** The request layer's own error texts in the current locale. */
  readonly text: (key: MessageKey, params?: TextParams) => string;
  readonly dataFallbacks: ManagerDataFallbacks;
}

export type SmartAssetKind = "metrics" | "actions" | "tasks";

const smartAssetPaths: Record<SmartAssetKind, string> = {
  metrics: "/metricView",
  actions: "/action",
  tasks: "/writeTask",
};

export interface OntologyAttribute {
  name: string;
  showName: string;
  type: string;
  attrDesc?: string;
  bizzkeyBool?: boolean;
  primaryKey?: boolean;
  enable?: boolean;
}

export interface OntologyObject {
  className: string;
  showName: string;
  classDesc: string;
  primaryKeyField: string;
  attrs: OntologyAttribute[];
}

export interface OntologyRelation {
  relationship: string;
  showName: string;
  fromclass: string;
  toclass: string;
  desc: string;
  fromField?: string;
  toField?: string;
}

export interface CreateOntologyObjectInput {
  className: string;
  /** Primary key attribute the backend saves with the class (an enabled varchar); must be id for the M3 data source. */
  primaryKeyName: string;
  showName: string;
  classDesc: string;
  /** Kept on the caller's draft; the owner's create interface sets these flags to false. */
  classToCard?: boolean;
  instanceToCard?: boolean;
  inStarChart?: boolean;
}

export interface CreateOntologyAttributeInput {
  className: string;
  name: string;
  showName: string;
  type: string;
  attrDesc: string;
  enable: boolean;
  bizzKey: boolean;
  primaryKey?: boolean;
}

export interface CreateOntologyRelationInput {
  relationship: string;
  fromclass: string;
  toclass: string;
  desc: string;
  /** Join fields submitted when visual modeling connects classes. */
  fromField?: string;
  toField?: string;
}

export interface SmartAsset {
  id?: string;
  name: string;
  description?: string | null;
  status?: string;
  origin?: string;
  modifyTimestamp?: number;
  /** Subject id that created this asset; resolve to a name through the subject directory. */
  createdBy?: string | null;
  /** Subject id that last published it; publication is the review moment. */
  reviewedBy?: string | null;
  function?: { name?: string } | null;
  [key: string]: unknown;
}

/** One step of a workflow: the role that owns it and the action it runs. */
export type WorkflowScope = "all" | "self_organization" | "self_subtree" | "self_descendants" | "initiated_by_self" | "assigned_to_self";
export interface RunContractRecord {
  className: string; idField?: string; stepField?: string; statusField?: string;
  orgField?: string; initiatorField?: string; assigneeField?: string;
  statusOpen?: string[]; statusDone?: string[]; statusRejected?: string[];
  candidateField?: string; workflowRefField?: string;
}
export interface WorkflowStepRecord {
  stepNo?: number;
  name?: string;
  roleCode?: string;
  actionId?: string;
  actionType?: string;
  scope: WorkflowScope;
  actorPolicy?: {
    mode: "none" | "rule" | "agent";
    metricViewId?: string;
    metricRevision?: string;
    principalField?: string;
    parameters?: Record<string, unknown>;
    parameterBindings?: Record<string, string>;
    valueMap?: Record<string, string>;
    executionPrincipalId?: string;
    agentId?: string;
    instruction?: string;
  };
  invocationMode?: "manual" | "automatic";
  caseScoped?: boolean;
  description?: string;
}

/**
 * An editable process definition. `status` reports its lifecycle and `version` its latest publication.
 * An active process can have unpublished edits, indicated by `hasDraft`.
 */
export interface WorkflowRecord {
  id?: string;
  name: string;
  description?: string | null;
  status?: string;
  version?: number | null;
  hasDraft?: boolean;
  runClassName?: string | null;
  runContract?: RunContractRecord | null;
  temporary?: boolean | null;
  caseFormSchema?: Record<string, unknown> | null;
  steps?: WorkflowStepRecord[];
  /** Subject id that created the process. */
  createdBy?: string | null;
  /** Subject id on the most recent activation — this object's review moment. */
  reviewedBy?: string | null;
}

export type ManagerClient = ReturnType<typeof createManagerClient>;

/** The Manager's data engine client over its own request layer; see `createManagerRequest`. */
export function createManagerClient(
  context: ManagerRequestContext,
  onAuthFailure: (status: ManagerAuthFailureStatus) => void
) {
  const transport = createManagerRequest(context, onAuthFailure);
  const { request, send, post } = transport;

  function requestSmartAsset(
    kind: SmartAssetKind,
    operation: string,
    body: Record<string, unknown>
  ) {
    return post(`${smartAssetPaths[kind]}/${operation}`, body);
  }

  /** Raw metadata; data browsing and visual modeling read their own fields. */
  function getMetas() {
    return post("/admin/getMetas", {});
  }

  async function loadOntology() {
    const response = await getMetas();
    const data = response.data || {};
    const objects = (data.classDef || []).map((item: Record<string, any>) => ({
      className: item.className,
      showName: item.displayLabel,
      classDesc: item.classDesc || context.dataFallbacks.noBusinessDescription,
      primaryKeyField: item.primaryKeyField,
      attrs: (item.attrs || []).map((attr: Record<string, any>) => ({
        name: attr.name,
        showName: attr.showName || attr.name,
        type: attr.type || "string",
        attrDesc: attr.attrDesc || "",
        enable: attr.enable !== false && String(attr.enable || "").toLowerCase() !== "false",
        bizzkeyBool:
          attr.bizzkeyBool === true ||
          attr.bizzkey === true ||
          String(attr.bizzkey || "")
            .trim()
            .toLowerCase() === "true",
        primaryKey:
          attr.primaryKey === true ||
          String(attr.primaryKey ?? "")
            .trim()
            .toLowerCase() === "true",
      })),
    })) as OntologyObject[];
    const relationSource = data.relationDef || data.relations || data.relationship_rule || [];
    const relations = (
      Array.isArray(relationSource)
        ? relationSource
        : Object.entries(relationSource).map(([relationship, relation]) => ({
            ...(relation as Record<string, unknown>),
            relationship,
          }))
    ).map((item: Record<string, any>) => ({
      relationship: item.relationship,
      showName:
        item.showName ||
        item.relationShowName ||
        item.relationshipShowName ||
        item.desc ||
        item.relationship,
      fromclass: item.fromclass,
      toclass: item.toclass,
      desc: item.desc || item.relationship,
      fromField: item.fromField,
      toField: item.toField,
    })) as OntologyRelation[];
    return { objects, relations };
  }

  function createOntologyObject(input: CreateOntologyObjectInput) {
    return post("/ontology/model/object-type/create", {
      className: input.className,
      primaryKeyName: input.primaryKeyName,
      showName: input.showName,
      classDesc: input.classDesc,
    });
  }

  async function updateOntologyObject(
    className: string,
    changes: { showName?: string; classDesc?: string }
  ) {
    // The owner saves the whole editable form; a caller that changed one field keeps the other from the stored model.
    const current =
      changes.showName === undefined || changes.classDesc === undefined
        ? ((await getMetas()).data?.classDef || []).find(
            (item: Record<string, unknown>) => item.className === className
          ) || {}
        : {};
    await post("/ontology/model/object-type/update", {
      className,
      showName: changes.showName ?? current.showName ?? "",
      classDesc: changes.classDesc ?? current.classDesc ?? "",
    });
  }

  function deleteOntologyObject(className: string) {
    return post("/ontology/model/object-type/delete", { className });
  }

  async function updateOntologyAttribute(
    className: string,
    attr: OntologyAttribute,
    changes: {
      showName?: string;
      attrDesc?: string;
      enable?: boolean;
      bizzkeyBool?: boolean;
      primaryKey?: boolean;
    }
  ) {
    await post("/ontology/model/attribute/update", {
      className,
      name: attr.name,
      showName: changes.showName ?? attr.showName,
      attrDesc: changes.attrDesc ?? attr.attrDesc ?? "",
      enable: changes.enable ?? attr.enable !== false,
      businessKey: changes.bizzkeyBool ?? Boolean(attr.bizzkeyBool),
    });
    if (changes.primaryKey) {
      await post("/ontology/model/attribute/primary-key", { className, name: attr.name });
    }
  }

  async function createOntologyAttribute(input: CreateOntologyAttributeInput) {
    await post("/ontology/model/attribute/create", {
      className: input.className,
      name: input.name,
      showName: input.showName,
      type: input.type,
      attrDesc: input.attrDesc,
      enable: input.enable,
      businessKey: input.bizzKey,
      primaryKey: input.primaryKey === true,
    });
  }

  function deleteOntologyAttribute(className: string, attrName: string) {
    return post("/ontology/model/attribute/delete", { className, name: attrName });
  }

  function updateOntologyRelation(relationship: string, changes: { desc: string; fromField: string; toField: string }) {
    return post("/ontology/model/relationship/update", { relationship, ...changes });
  }

  function createOntologyRelation(input: CreateOntologyRelationInput) {
    return post("/ontology/model/relationship/create", {
      relationship: input.relationship,
      fromclass: input.fromclass,
      toclass: input.toclass,
      desc: input.desc,
      fromField: input.fromField,
      toField: input.toField,
    });
  }

  function deleteOntologyRelation(relationName: string) {
    return post("/ontology/model/relationship/delete", { relationship: relationName });
  }

  /** Every skill of the domain, for the capability overview. Charts are drawn from a chart file, not by a skill. */
  async function loadSkills() {
    const response = await send("/skills", { method: "GET" }, "");
    // Declared as a list, so an answer without one is an empty list rather than undefined: a caller that iterates
    // this must not have to know that the service can answer with a body of another shape.
    return Array.isArray(response.skills)
      ? (response.skills as Array<{ id: string; title: string }>)
      : [];
  }

  /**
   * The author's own dashboards and one dashboard's cards: the charts a view or a product chart can be brought in from.
   * Reading uses the author's own credentials, so no chart grant is involved.
   */
  async function loadDashboards() {
    const response = await send("/dashboards", { method: "GET" }, "");
    return (response.data ?? []) as DashboardListItem[];
  }

  async function loadDashboard(id: string) {
    const response = await send(`/dashboards/${encodeURIComponent(id)}`, { method: "GET" }, "");
    return response.data as DashboardDetail;
  }

  async function loadViewLinks(className: string, primaryKey: string, relationship: string, direction: "incoming" | "outgoing", offset: number) {
    const ontology = await loadOntology();
    const relation = ontology.relations.find(item => item.relationship === relationship);
    if (!relation || (direction === "outgoing" ? relation.fromclass : relation.toclass) !== className) throw new Error(context.text("ovInvalidRelation"));
    const targetClass = direction === "outgoing" ? relation.toclass : relation.fromclass;
    const source = ontology.objects.find(item => item.className === className);
    const target = ontology.objects.find(item => item.className === targetClass);
    const sourcePk = source?.primaryKeyField;
    const targetPk = target?.primaryKeyField;
    if (!sourcePk || !targetPk || !target) throw new Error(context.text("ovPrimaryKeyRequired"));
    const targetFields = target.attrs
      .filter(attr => attr.enable !== false)
      .map(attr => ({ variable: "target", field: attr.name, as: attr.name }));
    if (!targetFields.some(field => field.field === targetPk)) {
      targetFields.push({ variable: "target", field: targetPk, as: targetPk });
    }
    const response = await post("/dsl/executeV1", { problem: "", answer: { steps: [{
      graph: { pattern_logic: "and", patterns: [{
        objects: [
          { idx: 0, variable: "source", class: className, conditions: { properties: { field: sourcePk, operator: "=", value: primaryKey } } },
          { idx: 1, variable: "target", class: targetClass },
        ],
        relationship: [{ from: direction === "outgoing" ? 0 : 1, to: direction === "outgoing" ? 1 : 0, type: [relationship] }],
      }] },
      output: { to_user: true, fields: targetFields,
        sort: { fields: [{ variable: "target", field: targetPk, order: "asc" }] }, limit: { count: 51, offset } },
    }] } });
    if (response.error) throw new Error(String(response.error));
    const result = response.data?.[0]?.answer;
    if (!Array.isArray(result)) throw new Error(context.text("ovUnexpectedResponse"));
    return { rows: result.slice(0, 50) as Record<string, unknown>[], hasMore: result.length > 50, targetClass, targetPk };
  }

  async function loadSmartAssets(kind: SmartAssetKind) {
    const response = await post(`${smartAssetPaths[kind]}/queryList`, {});
    const source = Array.isArray(response.data)
      ? response.data
      : Array.isArray(response)
        ? response
        : [];
    return source.map((asset: Record<string, unknown>) => ({
      ...asset,
      id: typeof asset.id === "string" ? asset.id : undefined,
      name: typeof asset.name === "string" ? asset.name : context.dataFallbacks.unnamedAsset,
      description: typeof asset.description === "string" ? asset.description : null,
      status: typeof asset.status === "string" ? asset.status : undefined,
      origin: typeof asset.origin === "string" ? asset.origin : undefined,
      modifyTimestamp:
        typeof asset.modifyTimestamp === "number" ? asset.modifyTimestamp : undefined,
      createdBy: typeof asset.createdBy === "string" ? asset.createdBy : null,
      reviewedBy: typeof asset.reviewedBy === "string" ? asset.reviewedBy : null,
      function: asset.function as SmartAsset["function"],
    })) as SmartAsset[];
  }

  /** The current domain's adapter type and this edition's installed adapters; visual modeling uses the current type's requiresJoinFields to decide whether relations take join fields. */
  async function listDataAdapters(): Promise<DataAdaptersData> {
    return (await send("/businessConfig/dataAdapters", { method: "GET" })).data;
  }

  /** The domain's workflows; a workflow is a published unit of authority, not a running process. */
  async function loadWorkflows(): Promise<WorkflowRecord[]> {
    const response = await post("/workflow/query", {});
    const source = Array.isArray(response.data) ? response.data : [];
    return source as WorkflowRecord[];
  }

  return {
    /** The data engine's endpoints as the platform's shared pages read them (the agents' model pages): the `data`. */
    dataEngine: {
      get: async (path: string): Promise<unknown> => (await send(path, { method: "GET" })).data,
      put: async (path: string, body: unknown): Promise<unknown> =>
        (await send(path, { method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) })).data,
    },
    /** Published MetricView reads: the same client apps get from the SDK. */
    metricViews: createMetricViewsClient(transport),
    /** Action execution: the same client apps get from the SDK. */
    actions: createActionsClient(transport),
    loadViewLinks,
    loadDashboards,
    loadDashboard,
    loadSkills,
    request,
    dispose: transport.dispose,
    requestSmartAsset,
    getMetas,
    loadOntology,
    createOntologyObject,
    updateOntologyObject,
    deleteOntologyObject,
    updateOntologyAttribute,
    createOntologyAttribute,
    deleteOntologyAttribute,
    updateOntologyRelation,
    createOntologyRelation,
    deleteOntologyRelation,
    loadSmartAssets,
    listDataAdapters,
    loadWorkflows,
  };
}

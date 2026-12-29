import { beforeEach, describe, expect, it, vi } from "vitest";
import { createHash } from "node:crypto";
import { readFileSync } from "node:fs";
import type { PanelOperationHost } from "../../product-panels/server-operations";

const platformPublishHistory = vi.hoisted(() => ({
  rows: [] as Array<{ id: string; intent: unknown }>,
  error: null as Error | null,
  inFlight: new Set<string>(),
  claimed: new Set<string>(),
  progressById: new Map<string, unknown>(),
}));

vi.mock("../../product-panels/operation-store", () => ({
  panelOperationStore: {
    listPlatformOntologyPublishIntents: vi.fn(async () => {
      if (platformPublishHistory.error) throw platformPublishHistory.error;
      return platformPublishHistory.rows;
    }),
    claimGewuPublishExecution: vi.fn(async (_owner: unknown, id: string, _planHash: string, progress: unknown) => {
      if (platformPublishHistory.claimed.has(id)) return false;
      if (platformPublishHistory.inFlight.size > 0) return false;
      platformPublishHistory.claimed.add(id);
      platformPublishHistory.progressById.set(id, progress);
      const status = progress && typeof progress === "object" ? (progress as { status?: unknown }).status : null;
      if (status !== "stopped") platformPublishHistory.inFlight.add(id);
      return true;
    }),
    setGewuPublishProgress: vi.fn(async (_owner: unknown, id: string, progress: unknown) => {
      platformPublishHistory.progressById.set(id, progress);
      const status = progress && typeof progress === "object" ? (progress as { status?: unknown }).status : null;
      if (status === "completed" || status === "failed" || status === "stopped" || status === "unknown") {
        platformPublishHistory.inFlight.delete(id);
      }
      return true;
    }),
  },
}));

const governance = vi.hoisted(() => ({
  calls: [] as Array<{ method: string; path: string; query?: Record<string, string | undefined> }>,
  list: [] as unknown,
  details: new Map<number, unknown>(),
  adoption: new Map<number, unknown>(),
  revisions: new Map<string, unknown>(),
}));

vi.mock("../../data-sync/governance-session", () => ({
  governanceSession: vi.fn(async () => ({ projectId: 7, accessToken: "fixture", expiresAt: 9_999_999_999 })),
  governanceApi: vi.fn(async (_owner: unknown, method: string, path: string, options?: { query?: Record<string, string | undefined> }) => {
    governance.calls.push({ method, path, query: options?.query });
    if (path === "/ontology/") return governance.list;
    const stateMatch = path.match(/^\/ontology\/(\d+)\/external-sync\/state$/);
    if (stateMatch) return governance.adoption.get(Number(stateMatch[1])) ?? null;
    const revisionMatch = path.match(/^\/ontology\/(\d+)\/revisions\/(\d+)$/);
    if (revisionMatch) return governance.revisions.get(`${revisionMatch[1]}:${revisionMatch[2]}`) ?? null;
    const detailMatch = path.match(/^\/ontology\/(\d+)$/);
    if (detailMatch) return governance.details.get(Number(detailMatch[1])) ?? null;
    throw new Error(`unexpected governance path ${path}`);
  }),
}));

import {
  inspectPlatformOntologyPublish,
  publishPlatformOntologyDefinition,
} from "../platform-ontology-publish";
import { gewuOperations } from "../operations";
// @ts-expect-error -- production ESM gate shared by both fused entrypoints
import { publishPlatformOntologyThroughBridge } from "../../../../../../applications/data-governance/component-package/shared/platform-ontology-publish.mjs";
// @ts-expect-error -- production ESM sync bridge used by the fused sync entrypoint
import { createSyncPlatformOntologyBridge } from "../../../../../../applications/data-governance/component-package/sync/src/platform-ontology-bridge.mjs";

const owner = { domainId: "domain-fixture", userId: "user-fixture" };
const actor = { owner, credentials: {} };

type ObjectSeed = { className: string; showName: string; description: string };
type AttributeSeed = {
  className: string; name: string; showName: string; type: string; description: string;
  enabled: boolean; primaryKey: boolean; businessKey: boolean; options: unknown[];
  governance: { owner: string; synonyms: string; businessValue: string; exposureRule: string; retirementCondition: string; designDecisions: string };
};
type RelationshipSeed = {
  relationship: string; fromClass: string; toClass: string; description: string;
  fromField: string; toField: string; owner: string; synonyms: string; designDecisions: string;
};
interface PlatformState {
  objects: ObjectSeed[];
  attributes: AttributeSeed[];
  relationships: RelationshipSeed[];
  interfaceTypes: unknown[];
  postBehavior: "apply" | "apply-empty-201" | "empty-201-no-apply" | "forbidden-403" | "refuse-409" | "refuse-422" | "timeout-408" | "transport-error" | "server-error-500" | "apply-then-500" | "apply-then-read-fail" | "apply-wrapped-201" | "apply-wrong-object-201" | "apply-wrong-identity-201" | "apply-missing-field-201" | "apply-noncontract-200" | "apply-invalid-json-201";
  writeAttempts: number;
  writeBodies: JsonObject[];
  failReadsAfterWrite: boolean;
  countOverride: Partial<Record<"objects" | "attributes" | "relationships", number>>;
  forbidGetPath?: string;
  failOnWriteAttempt?: number;
}

type JsonObject = Record<string, unknown>;

const emptyGovernance = { owner: "", synonyms: "", businessValue: "", exposureRule: "", retirementCondition: "", designDecisions: "" };

function attrsAsView(state: PlatformState, attribute: AttributeSeed): JsonObject {
  return {
    className: attribute.className, name: attribute.name, showName: attribute.showName, type: attribute.type,
    attrDesc: attribute.description, enable: attribute.enabled, businessKey: attribute.businessKey,
    primaryKey: attribute.primaryKey, ...(attribute.options.length ? { options: attribute.options } : {}),
    ...attribute.governance,
  };
}

function objectsAsView(state: PlatformState): JsonObject[] {
  return state.objects.map(object => {
    const attrs = state.attributes.filter(item => item.className === object.className);
    const primary = attrs.find(item => item.primaryKey);
    const rels = state.relationships.filter(item => item.fromClass === object.className || item.toClass === object.className);
    return {
      className: object.className, showName: object.showName, classDesc: object.description,
      attributeCount: attrs.length, businessKeyCount: attrs.filter(item => item.businessKey).length,
      relationshipCount: rels.length,
      primaryKey: primary
        ? { status: primary.enabled ? "ok" : "disabled", count: 1, name: primary.name, showName: primary.showName }
        : { status: "missing", count: 0 },
      searchableAttributes: [...new Set(attrs.flatMap(item => [item.showName, item.name]))],
      owner: "", synonyms: "", modelTier: "", coreLocked: false, capabilityTags: "", lifecycleNotes: "", designDecisions: "",
      displayLabel: object.showName || object.className,
    };
  });
}

function relationshipsAsView(state: PlatformState): JsonObject[] {
  const objectName = new Map(state.objects.map(item => [item.className, item.showName || item.className]));
  return state.relationships.map(item => ({
    relationship: item.relationship, fromclass: item.fromClass, toclass: item.toClass,
    desc: item.description, fromField: item.fromField, toField: item.toField,
    fromShowName: objectName.get(item.fromClass) || item.fromClass, toShowName: objectName.get(item.toClass) || item.toClass,
    owner: item.owner, synonyms: item.synonyms, designDecisions: item.designDecisions,
  }));
}

function applyPost(state: PlatformState, path: string, body: JsonObject): void {
  if (path.endsWith("/object-type/create")) {
    const className = String(body.className || "");
    state.objects.push({ className, showName: String(body.showName || className), description: String(body.classDesc || "") });
    const primaryKeyName = String(body.primaryKeyName || "");
    state.attributes.push({
      className, name: primaryKeyName, showName: primaryKeyName, type: "varchar", description: "",
      enabled: true, primaryKey: true, businessKey: false, options: [], governance: { ...emptyGovernance },
    });
    return;
  }
  if (path.endsWith("/object-type/update")) {
    const object = state.objects.find(item => item.className === String(body.className || ""));
    if (object) {
      object.showName = String(body.showName || "");
      object.description = String(body.classDesc || "");
    }
    return;
  }
  if (path.endsWith("/object-type/delete")) {
    const className = String(body.className || "");
    state.objects = state.objects.filter(item => item.className !== className);
    state.attributes = state.attributes.filter(item => item.className !== className);
    state.relationships = state.relationships.filter(item => item.fromClass !== className && item.toClass !== className);
    return;
  }
  if (path.endsWith("/attribute/create")) {
    state.attributes.push({
      className: String(body.className || ""), name: String(body.name || ""), showName: String(body.showName || ""),
      type: String(body.type || ""), description: String(body.attrDesc || ""), enabled: Boolean(body.enable),
      primaryKey: Boolean(body.primaryKey), businessKey: Boolean(body.businessKey), options: Array.isArray(body.options) ? body.options : [],
      governance: {
        owner: String(body.owner || ""), synonyms: String(body.synonyms || ""), businessValue: String(body.businessValue || ""),
        exposureRule: String(body.exposureRule || ""), retirementCondition: String(body.retirementCondition || ""),
        designDecisions: String(body.designDecisions || ""),
      },
    });
    return;
  }
  if (path.endsWith("/attribute/update")) {
    const attribute = state.attributes.find(item => item.className === String(body.className || "") && item.name === String(body.name || ""));
    if (attribute) {
      attribute.showName = String(body.showName || "");
      attribute.description = String(body.attrDesc || "");
      attribute.enabled = Boolean(body.enable);
      attribute.primaryKey = Boolean(body.primaryKey);
      attribute.businessKey = Boolean(body.businessKey);
      attribute.options = Array.isArray(body.options) ? [...body.options] : [];
      attribute.governance = {
        owner: String(body.owner || ""), synonyms: String(body.synonyms || ""), businessValue: String(body.businessValue || ""),
        exposureRule: String(body.exposureRule || ""), retirementCondition: String(body.retirementCondition || ""),
        designDecisions: String(body.designDecisions || ""),
      };
    }
    return;
  }
  if (path.endsWith("/attribute/delete")) {
    state.attributes = state.attributes.filter(item => !(item.className === String(body.className || "") && item.name === String(body.name || "")));
    return;
  }
  if (path.endsWith("/relationship/create")) {
    state.relationships.push({
      relationship: String(body.relationship || ""), fromClass: String(body.fromclass || ""), toClass: String(body.toclass || ""),
      description: String(body.desc || ""), fromField: String(body.fromField || ""), toField: String(body.toField || ""),
      owner: String(body.owner || ""), synonyms: String(body.synonyms || ""), designDecisions: String(body.designDecisions || ""),
    });
    return;
  }
  if (path.endsWith("/relationship/update")) {
    const relationship = state.relationships.find(item => item.relationship === String(body.relationship || ""));
    if (relationship) {
      relationship.description = String(body.desc || "");
      relationship.fromField = String(body.fromField || "");
      relationship.toField = String(body.toField || "");
      relationship.owner = String(body.owner || "");
      relationship.synonyms = String(body.synonyms || "");
      relationship.designDecisions = String(body.designDecisions || "");
    }
    return;
  }
  if (path.endsWith("/relationship/delete")) {
    state.relationships = state.relationships.filter(item => item.relationship !== String(body.relationship || ""));
  }
}

function createdView(state: PlatformState, path: string, body: JsonObject): JsonObject {
  if (path.endsWith("/object-type/create") || path.endsWith("/object-type/update")) {
    return objectsAsView(state).find(item => item.className === String(body.className || "")) ?? {};
  }
  if (path.endsWith("/object-type/delete")) return { relationships: [] };
  if (path.endsWith("/attribute/create") || path.endsWith("/attribute/update")) {
    const attribute = state.attributes.find(item => item.className === String(body.className || "") && item.name === String(body.name || ""));
    return attribute ? attrsAsView(state, attribute) : {};
  }
  if (path.endsWith("/attribute/delete")) return {};
  if (path.endsWith("/relationship/create") || path.endsWith("/relationship/update")) {
    const relationship = state.relationships.find(item => item.relationship === String(body.relationship || ""));
    return relationship ? relationshipsAsView(state).find(item => item.relationship === relationship.relationship) ?? {} : {};
  }
  if (path.endsWith("/relationship/delete")) return {};
  return {};
}

function receiptNegativeView(state: PlatformState, path: string, body: JsonObject, mode: string): JsonObject {
  const view = createdView(state, path, body);
  if (mode === "apply-wrong-object-201") {
    if (path.endsWith("/object-type/create")) {
      const attribute = state.attributes[state.attributes.length - 1];
      return attribute ? attrsAsView(state, attribute) : {};
    }
    const objectView = objectsAsView(state)[0];
    return objectView ?? {};
  }
  if (mode === "apply-wrong-identity-201") {
    if (path.endsWith("/object-type/create") || path.endsWith("/attribute/create")) return { ...view, className: "WrongIdentity" };
    return { ...view, relationship: "WrongIdentity" };
  }
  if (mode === "apply-missing-field-201") {
    const copy = { ...view };
    if (path.endsWith("/object-type/create")) delete copy.primaryKey;
    else if (path.endsWith("/attribute/create")) delete copy.enable;
    else delete copy.fromclass;
    return copy;
  }
  return view;
}
function jsonResponse(value: unknown, status = 200): Response {
  return new Response(JSON.stringify(value), { status, headers: { "Content-Type": "application/json" } });
}

function fixtureHost(state: PlatformState) {
  const calls: Array<{ url: string; method: string; body?: JsonObject }> = [];
  const request = vi.fn(async (url: string, init: RequestInit = {}) => {
    const method = String(init.method ?? "GET").toUpperCase();
    const parsed = new URL(url, "http://localhost");
    const parsedBody = typeof init.body === "string" ? JSON.parse(init.body) as JsonObject : undefined;
    calls.push({ url, method, ...(parsedBody ? { body: parsedBody } : {}) });
    const path = parsed.pathname.replace(/^\/api\/data-query/, "");
    if (method === "GET") {
      if (state.forbidGetPath === path) return jsonResponse({ error: { code: "FORBIDDEN" } }, 403);
      if (state.failReadsAfterWrite && state.writeAttempts > 0) return jsonResponse({ error: { code: "UNAVAILABLE" } }, 503);
      if (path === "/ontology/model/object-types") {
        if (parsed.searchParams.get("countOnly") === "true") return jsonResponse({ total: state.countOverride.objects ?? state.objects.length });
        return jsonResponse(objectsAsView(state));
      }
      if (path === "/ontology/model/attributes") {
        if (parsed.searchParams.get("countOnly") === "true") return jsonResponse({ total: state.countOverride.attributes ?? state.attributes.length });
        return jsonResponse(state.attributes.map(item => attrsAsView(state, item)));
      }
      if (path === "/ontology/model/relationships") {
        if (parsed.searchParams.get("countOnly") === "true") return jsonResponse({ total: state.countOverride.relationships ?? state.relationships.length });
        return jsonResponse(relationshipsAsView(state));
      }
      if (path === "/ontology/model/interface-types") return jsonResponse(state.interfaceTypes);
      return jsonResponse({ error: { code: "NOT_FOUND" } }, 404);
    }
    if (method === "POST") {
      state.writeAttempts += 1;
      state.writeBodies.push(parsedBody ?? {});
      const behavior = !state.failOnWriteAttempt || state.writeAttempts === state.failOnWriteAttempt ? state.postBehavior : "apply";
      if (behavior === "transport-error") throw new TypeError("fixture transport failure");
      if (behavior === "forbidden-403") return jsonResponse({ error: { code: "FORBIDDEN" } }, 403);
      if (behavior === "refuse-409") return jsonResponse({ error: { code: "CONFLICT" } }, 409);
      if (behavior === "refuse-422") return jsonResponse({ error: { code: "FIELD_VALIDATION_FAILED" } }, 422);
      if (behavior === "timeout-408") return jsonResponse({ error: { code: "REQUEST_TIMEOUT" } }, 408);
      if (behavior === "server-error-500") return jsonResponse({ error: { code: "INTERNAL" } }, 500);
      if (behavior === "empty-201-no-apply") return new Response(null, { status: 201 });
      const requestBody = parsedBody ?? {};
      const successStatus = path.endsWith("/create") ? 201 : 200;
      applyPost(state, path, requestBody);
      const view = createdView(state, path, requestBody);
      if (behavior === "apply-then-500") return jsonResponse({ error: { code: "INTERNAL" } }, 500);
      if (behavior === "apply-then-read-fail") {
        state.failReadsAfterWrite = true;
        return jsonResponse(view, successStatus);
      }
      if (behavior === "apply-empty-201") return new Response(null, { status: 201 });
      if (behavior === "apply-wrapped-201") return jsonResponse({ success: true, data: view }, 201);
      if (behavior === "apply-wrong-object-201" || behavior === "apply-wrong-identity-201" ||
          behavior === "apply-missing-field-201") {
        return jsonResponse(receiptNegativeView(state, path, requestBody, behavior), 201);
      }
      if (behavior === "apply-noncontract-200") return jsonResponse(view, 200);
      if (behavior === "apply-invalid-json-201") {
        return new Response("{invalid-json", { status: 201, headers: { "Content-Type": "application/json" } });
      }
      return jsonResponse(view, successStatus);
    }
    return jsonResponse({ error: { code: "METHOD_NOT_ALLOWED" } }, 405);
  });
  const host = { initiator: actor, executor: actor, request, requestWorkbench: vi.fn() } as unknown as PanelOperationHost;
  return { host, calls };
}

function emptyPlatform(postBehavior: PlatformState["postBehavior"] = "apply"): PlatformState {
  return {
    objects: [], attributes: [], relationships: [], interfaceTypes: [],
    postBehavior, writeAttempts: 0, writeBodies: [], failReadsAfterWrite: false, countOverride: {},
  };
}

function customerPlatform(postBehavior: PlatformState["postBehavior"] = "apply"): PlatformState {
  return {
    objects: [{ className: "Customer", showName: "客户", description: "客户对象" }],
    attributes: [{
      className: "Customer", name: "id", showName: "id", type: "varchar", description: "",
      enabled: true, primaryKey: true, businessKey: false, options: [], governance: { ...emptyGovernance },
    }],
    relationships: [], interfaceTypes: [],
    postBehavior, writeAttempts: 0, writeBodies: [], failReadsAfterWrite: false, countOverride: {},
  };
}

function structuredDraft() {
  const identity = { datasource_id: 1, id_expression: "source_no", object_id_algorithm: "object_id_v2",
    object_type_uid: "inspection", primary_source_table: "slips", source_key_fields: ["source_no"] };
  const amount = { attr_key: "qty", data_type: "decimal", alias: "合格数量", constraint_spec: { schema_version: "attribute_contract/v1" } };
  return {
    classes: [
      { entity_id: 1, entity_key: "Slip", class_name: "Slip", identity_rule: identity, primary_key: identity,
        primary_key_fields: ["source_no"], attributes: [
          { attr_key: "id", is_primary_key: true, data_type: "string", alias: "唯一标识", description: "系统生成",
            generation_rule_ref: "identity_rule", generation_spec: { system_generated: true, identity_attribute_contract: "identity-attribute-rid/v1" } },
          amount, { ...amount, attr_key: "rejected", data_type: "numeric", alias: "拒收数量" },
        ] },
      { entity_id: 2, entity_key: "Batch", class_name: "Batch", identity_rule: {}, primary_key: {}, primary_key_fields: [],
        attributes: [{ attr_key: "code", data_type: "string" }] },
    ],
    relationships: ["deferred", "semantic_only"].map((mode, i) => ({
      relationship_key: "edge_" + i, from_class: i ? "Slip" : "Batch", to_class: i ? "Batch" : "Slip",
      predicate_zh: "归入", edge_alias: "归入", predicate_en: "grouped_under", edge_name: "grouped_under",
      direction: "forward", cardinality: "many_to_one", materialization_mode: mode,
      relationship_definition: { version: "object-relationship/v1", realization: mode, match: {} },
    })),
  };
}

function ruleFixture() {
  const state = customerPlatform();
  const { host } = fixtureHost(state);
  const fallback = host.request;
  const raw: JsonObject = { datasetdesc: "existing", classlist: ["Customer"], relationship_rule: {},
    classDef: [{ className: "Customer", classDesc: "客户对象", showName: "客户", classToCard: true,
      attrs: [{ name: "id", type: "varchar", showName: "id", enable: true, bizzkey: false, primaryKey: true }] }] };
  const reads = vi.fn(() => jsonResponse({ success: true, data: raw }));
  const submit = vi.fn((body: any) => {
    raw.classlist = body.classList;
    raw.classDef = body.classDefs.map(({ name, desc, attrs, ...c }: any) => ({ ...c, className: name, classDesc: desc,
      attrs: attrs.map(({ desc, bizzKey, ...a }: any) => ({ ...a, attrDesc: desc, bizzkey: bizzKey })) }));
    raw.relationship_rule = Object.fromEntries(Object.entries(body.relationshipDefs).map(([key, item]) => {
      const { fromClass, toClass, ...rest } = item as JsonObject;
      // The Java importer explicitly sets both optional join fields to null.
      return [key, { fromField: null, toField: null, ...rest, fromclass: fromClass, toclass: toClass, fromdesc: "", todesc: "" }];
    }));
    state.objects = body.classDefs.map((c: any) => ({ className: c.name, showName: c.showName, description: c.desc }));
    state.attributes = body.classDefs.flatMap((c: any) => c.attrs.map((a: any) => ({ ...a, className: c.name,
      description: a.desc, enabled: a.enable, businessKey: a.bizzKey, options: [], governance: emptyGovernance })));
    state.relationships = Object.entries(body.relationshipDefs).map(([relationship, edge]: [string, any]) => ({
      ...edge, relationship, description: edge.desc, fromField: "", toField: "", owner: "", synonyms: "", designDecisions: "",
    }));
    return jsonResponse({ success: true });
  });
  host.request = async (url, init) => {
    if (url.endsWith("/admin/getMetas") && init.method === "POST") return reads();
    if (url.endsWith("/admin/setSchema") && init.method === "POST") return submit(JSON.parse(String(init.body)));
    return fallback(url, init);
  };
  return { host, raw, state, reads, submit };
}

function documentDraft(extraAttribute = false) {
  return {
    namespace: "document_ontology", version: "v3.2", status: "draft",
    classes: [{
      entity_key: "DocConcept", class_name: "DocConcept", class_alias: "文档概念", name_zh: "文档概念", name_en: "DocConcept",
      description: "文档概念对象",
      identity_rule: {},
      attributes: [
        { attr_key: "doc_id", name: "doc_id", alias: "doc_id", name_zh: "doc_id", name_en: "doc_id", data_type: "varchar", enabled: true, is_primary_key: true, description: "", governance_spec: {} },
        ...(extraAttribute ? [{ attr_key: "title", name: "title", alias: "标题", name_zh: "标题", name_en: "title", data_type: "varchar", enabled: true, required: false, description: "标题", governance_spec: {} }] : []),
      ],
    }],
    relationships: [],
  };
}

function multiObjectDocumentDraft() {
  const pk = (name: string) => ({
    attr_key: name, name, alias: name, name_zh: name, name_en: name, data_type: "varchar",
    enabled: true, is_primary_key: true, description: "", governance_spec: {},
  });
  const field = (name: string, alias: string, description: string) => ({
    attr_key: name, name, alias, name_zh: alias, name_en: name, data_type: "varchar",
    enabled: true, required: false, description, governance_spec: {},
  });
  return {
    namespace: "document_ontology", version: "v4.0", status: "draft",
    classes: [
      { entity_key: "DocA", class_name: "DocA", class_alias: "文档甲", description: "文档甲对象", identity_rule: {},
        attributes: [pk("doc_a_id"), field("title", "标题", "文档标题")] },
      { entity_key: "DocB", class_name: "DocB", class_alias: "文档乙", description: "文档乙对象", identity_rule: {},
        attributes: [pk("doc_b_id"), field("code", "编号", "文档编号")] },
    ],
    relationships: [{
      relationship_key: "references", from_class: "DocA", to_class: "DocB",
      description: "文档甲引用文档乙", from_field: "doc_a_id", to_field: "doc_b_id",
    }],
  };
}

function objectDraft(className: string, alias: string, description: string, version: string) {
  return {
    namespace: "document_ontology", version, status: "draft",
    classes: [{ entity_key: className, class_alias: alias, description, identity_rule: {},
      attributes: [{ attr_key: "id", name: "id", alias: "id", name_zh: "id", name_en: "id", data_type: "varchar", enabled: true, is_primary_key: true, description: "", governance_spec: {} }] }],
    relationships: [],
  };
}

function incrementalAttributeDraft() {
  return {
    namespace: "document_ontology", version: "v3.3", status: "draft",
    classes: [{
      entity_key: "Customer", class_name: "Customer", class_alias: "客户", description: "客户对象", identity_rule: {},
      attributes: [
        { attr_key: "id", name: "id", alias: "id", data_type: "varchar", enabled: true, is_primary_key: true, description: "", governance_spec: {} },
        { attr_key: "tier", name: "tier", alias: "等级", data_type: "varchar", enabled: true, required: false, description: "客户等级", governance_spec: {} },
      ],
    }],
    relationships: [],
  };
}

function incrementalRelationshipDraft() {
  return {
    namespace: "document_ontology", version: "v3.4", status: "draft",
    classes: [
      { entity_key: "Customer", class_alias: "客户", description: "客户", identity_rule: {}, attributes: [{ attr_key: "id", name: "id", alias: "id", data_type: "varchar", type: "varchar", enabled: true, is_primary_key: true, description: "", governance_spec: {} }] },
      { entity_key: "Order", class_alias: "订单", description: "订单", identity_rule: {}, attributes: [{ attr_key: "id", name: "id", alias: "id", data_type: "varchar", enabled: true, is_primary_key: true, description: "", governance_spec: {} }] },
    ],
    relationships: [{ relationship_key: "places", from_class: "Customer", to_class: "Order", description: "客户下单" }],
  };
}

function setDraft(ontologyId: number, model: unknown, version = "v3.2") {
  governance.details.set(ontologyId, { id: ontologyId, project_id: 7, version, status: "draft", namespace: "document_ontology", updated_at: `2026-12-24T10:0${ontologyId % 10}:00Z`, model_json: model });
  if (Array.isArray(governance.list)) {
    const row = governance.list.map(value => value && typeof value === "object" ? value as Record<string, unknown> : null)
      .find(value => value && Number(value.id) === ontologyId);
    if (row) Object.assign(row, { version, status: "draft", namespace: "document_ontology" });
  }
}

beforeEach(() => {
  governance.calls.length = 0;
  governance.list = [];
  governance.details.clear();
  governance.adoption.clear();
  governance.revisions.clear();
  platformPublishHistory.rows.length = 0;
  platformPublishHistory.error = null;
  platformPublishHistory.inFlight.clear();
  platformPublishHistory.claimed.clear();
  platformPublishHistory.progressById.clear();
  governance.list = [
    { id: 41, project_id: 7, version: "v3.1", status: "draft", namespace: "other_ontology" },
    { id: 42, project_id: 7, version: "v3.2", status: "draft", namespace: "document_ontology" },
  ];
  setDraft(42, documentDraft(), "v3.2");
});

function operation(name: string) {
  const found = gewuOperations.find(item => item.handlerRef === `gewu.${name}`);
  if (!found) throw new Error(`missing operation ${name}`);
  return found as unknown as {
    prepareCall?: (host: PanelOperationHost, call: { target: null; input: Record<string, unknown> }, context: Record<string, unknown>) => Promise<unknown>;
    inspectImpact?: { handlerRef: string; inspect: (host: PanelOperationHost, calls: Array<{ target: null; input: Record<string, unknown> }>) => Promise<Record<string, unknown> | null> };
    execute: (host: PanelOperationHost, target: null, input: Record<string, unknown>, intentId: string, basis?: unknown) => Promise<Record<string, unknown>>;
  };
}

async function confirmAndExecute(host: PanelOperationHost, ontologyId: number, intentId: string) {
  const publish = operation("publishPlatformOntology");
  if (!publish.inspectImpact) throw new Error("missing publish impact inspector");
  const impact = await publish.inspectImpact.inspect(host, [{ target: null, input: { args: [ontologyId] } }]);
  return publish.execute(host, null, { args: [ontologyId] }, intentId, impact?.basis);
}

function persistAttempt(id: string, basis: unknown, outcome: unknown, args: unknown[] = [42]) {
  const planHash = basis && typeof basis === "object" && !Array.isArray(basis)
    ? (basis as Record<string, unknown>).planHash : undefined;
  const progress = platformPublishHistory.progressById.get(id);
  platformPublishHistory.rows.push({
    id,
    intent: {
      intentId: id, dispatched: true, operation: { handlerRef: "gewu.publishPlatformOntology" },
      call: { input: { args } }, basis, outcome,
      ...(progress ? { gewuPublishProgress: progress } : {}),
    },
  });
  return planHash;
}

function resetPublishHistory() {
  platformPublishHistory.rows.length = 0;
  platformPublishHistory.error = null;
  platformPublishHistory.inFlight.clear();
  platformPublishHistory.claimed.clear();
  platformPublishHistory.progressById.clear();
}

function realBridgeMember(host: PanelOperationHost, mode: "sync" | "modeling") {
  let sequence = 0;
  const key = mode === "sync" ? "sync" : "publish";
  const operationPrefix = mode === "modeling" ? "gewu_" : "";
  const previewId = `${key}.${operationPrefix}previewPlatformOntologyPublish`;
  const publishId = `${key}.${operationPrefix}publishPlatformOntology`;
  return {
    key,
    instance: {
      operationIdOf(slot: string, name: string) { return `${slot}.${name}`; },
      async readOperation(operationId: string, request: { input: { args: unknown[] } }) {
        if (operationId !== previewId) throw new Error(`unexpected read operation ${operationId}`);
        const handler = gewuOperations.find(item => item.handlerRef === "gewu.previewPlatformOntologyPublish") as
          { execute: (host: PanelOperationHost, call: { input: { args: unknown[] } }) => Promise<unknown> } | undefined;
        if (!handler) throw new Error(`missing read operation ${operationId}`);
        return handler.execute(host, request);
      },
      async writeOperation(operationId: string, request: { call: { target: null; input: { args: unknown[] } } }) {
        if (operationId !== publishId) throw new Error(`unexpected write operation ${operationId}`);
        const publish = operation("publishPlatformOntology");
        const intentId = `bridge-intent-${String(++sequence).padStart(3, "0")}`;
        const impact = await publish.inspectImpact!.inspect(host, [request.call]);
        const outcome = await publish.execute(host, null, request.call.input, intentId, impact?.basis);
        persistAttempt(intentId, impact?.basis, outcome, request.call.input.args);
        return { decision: "confirm", response: { kind: "dispatched", outcome } };
      },
    },
  };
}

function syncWriteResultData(result: { decision?: string; response?: { kind?: string; outcome?: Record<string, unknown> } } | null) {
  if (!result || result.decision !== "confirm" || result.response?.kind !== "dispatched") throw new Error("发布已取消或未派发");
  const outcome = result.response.outcome;
  if (outcome?.kind === "success") return outcome.data ?? {};
  const failure = Object.assign(new Error(String(outcome?.message || "发布失败")), {
    code: typeof outcome?.code === "string" ? outcome.code : "",
    outcomeKind: typeof outcome?.kind === "string" ? outcome.kind : "",
  });
  throw failure;
}

async function productionSyncPublishBridge(host: PanelOperationHost) {
  return createSyncPlatformOntologyBridge(realBridgeMember(host, "sync"), syncWriteResultData as never);
}

async function productionModelingPublishBridge(host: PanelOperationHost) {
  const panelPath = new URL("../../../../../../packages/builtin-panels/governance/datagov-workbench/panel.mjs", import.meta.url);
  const source = readFileSync(panelPath, "utf8").replace(/^import .*$/gm, "");
  const AsyncFunction = Object.getPrototypeOf(async function () {}).constructor;
  let provided: Record<string, (...args: unknown[]) => Promise<unknown>> | null = null;
  const member = realBridgeMember(host, "modeling");
  await new AsyncFunction("mountPanel", "usePanelContext", "usePanelOperation", "provide", "shallowRef", source)(
    async (config: { setup: () => Promise<void> }) => { await config.setup(); },
    () => ({ instance: member.instance }),
    () => undefined,
    (name: string, value: Record<string, (...args: unknown[]) => Promise<unknown>>) => {
      if (name === "gewu.modeling.ops.v1") provided = value;
    },
    (value: unknown) => ({ value }),
  );
  if (!provided) throw new Error("modeling panel bridge was not provided");
  return provided;
}
async function seedOwnedObject(model: unknown, version: string, id: string, ontologyId = 42) {
  const { host } = fixtureHost(emptyPlatform());
  setDraft(ontologyId, model, version);
  const publish = operation("publishPlatformOntology");
  const impact = await publish.inspectImpact!.inspect(host, [{ target: null, input: { args: [ontologyId] } }]);
  const receipt = await publish.execute(host, null, { args: [ontologyId] }, id, impact?.basis);
  expect(receipt.kind).toBe("success");
  const result = (receipt.data as { result: unknown }).result;
  platformPublishHistory.rows.push({
    id,
    intent: {
      intentId: id,
      dispatched: true,
      operation: { handlerRef: "gewu.publishPlatformOntology" },
      call: { input: { args: [ontologyId] } },
      basis: impact?.basis,
      outcome: { kind: "success", data: { result } },
      ...(platformPublishHistory.progressById.get(id)
        ? { gewuPublishProgress: platformPublishHistory.progressById.get(id) } : {}),
    },
  });
  return result;
}

describe("GEWU-R6.1 formal ontology publish boundary", () => {
  it("binds the explicitly selected ontology instead of taking the first project row and never writes during preview", async () => {
    const { host, calls } = fixtureHost(emptyPlatform());
    const preview = await inspectPlatformOntologyPublish(host, 42);
    expect(preview.projectId).toBe(7);
    expect(preview.ontologyId).toBe(42);
    expect(preview.sourceVersion).toBe("v3.2");
    expect(preview.platformVersionAvailable).toBe(false);
    expect(preview.zeroWrites).toBe(true);
    expect(preview.plan.kind).toBe("create_object");
    expect(preview.capability.available).toBe(true);
    expect(preview.blockers).toEqual([]);
    expect(governance.calls.every(call => call.method === "GET")).toBe(true);
    expect(governance.calls.some(call => call.path === "/ontology/42")).toBe(true);
    expect(governance.calls.some(call => call.path === "/ontology/41")).toBe(false);
    expect(governance.calls.some(call => /external-sync|\/revisions\//.test(call.path))).toBe(false);
    expect(preview.attribution).toMatchObject({ status: "unavailable", source: "positive-publish-confirmation", recordCount: 0 });
    expect(calls.every(call => call.method === "GET")).toBe(true);
    expect(calls.some(call => call.url.includes("countOnly=true"))).toBe(true);
    await expect(inspectPlatformOntologyPublish(host, 0)).rejects.toMatchObject({ status: 400, code: "PLATFORM_ONTOLOGY_SELECTION_REQUIRED" });
    governance.list = [
      { id: 42, project_id: 7, version: "v3.2", namespace: "document_ontology" },
      { id: 42, project_id: 7, version: "v3.2", namespace: "document_ontology" },
    ];
    await expect(inspectPlatformOntologyPublish(host, 42)).rejects.toMatchObject({ status: 409, code: "PLATFORM_ONTOLOGY_SELECTION_INVALID" });
  });

  it("publishes a pure-document single object through the real named operations, verifies same-source readback, and stays idempotent", async () => {
    const { host, calls } = fixtureHost(emptyPlatform());
    setDraft(42, documentDraft(), "v3.2");
    const previewOp = gewuOperations.find(item => item.handlerRef === "gewu.previewPlatformOntologyPublish") as unknown as {
      execute: (host: PanelOperationHost, call: { input: { args: unknown[] } }) => Promise<Record<string, unknown>>;
    };
    const previewRead = await previewOp.execute(host, { input: { args: [42] } });
    expect(previewRead.kind).toBe("json");
    expect((previewRead.value as any).plan.kind).toBe("create_object");

    const publish = operation("publishPlatformOntology");
    const confirmation = await publish.inspectImpact!.inspect(host, [{ target: null, input: { args: [42] } }]);
    const first = await publish.execute(host, null, { args: [42] }, "intent-platform-1", confirmation?.basis);
    expect(first.kind).toBe("success");
    expect((first.data as any).result).toMatchObject({
      status: "executed", applied: true, operation: "createObjectType", projectId: 7, ontologyId: 42,
      verification: { complete: true, platformReadback: true, sourceReadback: true, constraintsVerified: false, platformVersionVerified: false },
      attribution: { attributable: true, definitionKeys: ["object:DocConcept", "attribute:DocConcept.doc_id"] },
    });
    expect((first.data as any).result.message).not.toMatch(/全部|版本一致|约束一致/);
    expect((first.data as any).result.message).toContain("不在可核对范围");
    expect(calls.filter(call => call.method === "POST")).toHaveLength(1);
    expect(calls.filter(call => call.method === "POST")[0]).toMatchObject({
      url: "/api/data-query/ontology/model/object-type/create",
      body: { className: "DocConcept", primaryKeyName: "doc_id", showName: "文档概念", classDesc: "文档概念对象" },
    });
    expect(calls.some(call => /publish-current|publish-platform|publish-native|onn-sync|sync-runs|admin\/setSchema/.test(call.url))).toBe(false);
    expect(calls.every(call => call.method === "GET" || call.method === "POST")).toBe(true);

    const beforeRetryPosts = calls.filter(call => call.method === "POST").length;
    const replay = await publish.execute(host, null, { args: [42] }, "intent-platform-replay", confirmation?.basis);
    expect(replay).toMatchObject({ kind: "success", data: { result: { status: "already_synchronized", applied: false,
      attribution: { attributable: false, definitionKeys: [] } } } });
    expect((replay.data as any).result.message).toContain("不建立归属");
    expect(calls.filter(call => call.method === "POST")).toHaveLength(beforeRetryPosts);
  });

  it("does not attribute a matched object create unless the 201 ObjectTypeView receipt is contract-valid", async () => {
    const behaviors = [
      "apply-empty-201", "apply-wrapped-201", "apply-wrong-object-201", "apply-wrong-identity-201",
      "apply-missing-field-201", "apply-noncontract-200", "apply-invalid-json-201",
    ] as const;
    for (const behavior of behaviors) {
      const state = emptyPlatform(behavior);
      const host = fixtureHost(state);
      const outcome = await confirmAndExecute(host.host, 42, `intent-receipt-${behavior}`);
      expect(outcome.kind, behavior).toBe("unknown");
      expect(outcome.message, behavior).toContain("不能认定是本次写入成功");
      expect(state.writeAttempts, behavior).toBe(1);
      expect(state.objects.map(item => item.className), behavior).toEqual(["DocConcept"]);
      expect(host.calls.filter(call => call.method === "POST"), behavior).toHaveLength(1);
    }
  });
  it("blocks first creation when publish history cannot be read and distinguishes a successful empty history", async () => {
    platformPublishHistory.error = new Error("operation store unavailable");
    const unavailableState = emptyPlatform();
    const unavailableHost = fixtureHost(unavailableState);
    const unavailablePreview = await inspectPlatformOntologyPublish(unavailableHost.host, 42);
    expect(unavailablePreview.attribution).toMatchObject({ status: "incomplete", recordCount: 0, unsettled: null });
    expect(unavailablePreview.plan.kind).toBe("blocked");
    expect(unavailablePreview.blockers.some(item => item.code === "PLATFORM_ONTOLOGY_PUBLISH_HISTORY_UNAVAILABLE")).toBe(true);
    expect(unavailablePreview.plan.basis).toBeNull();
    expect(unavailableState.writeAttempts).toBe(0);

    platformPublishHistory.error = null;
    const emptyState = emptyPlatform();
    const emptyHost = fixtureHost(emptyState);
    const emptyPreview = await inspectPlatformOntologyPublish(emptyHost.host, 42);
    expect(emptyPreview.attribution).toMatchObject({ status: "unavailable", recordCount: 0, unsettled: null });
    expect(emptyPreview.blockers).toEqual([]);
    expect(emptyPreview.plan.kind).toBe("create_object");
    const created = await confirmAndExecute(emptyHost.host, 42, "intent-empty-history");
    expect(created.kind).toBe("success");
    expect(emptyState.writeAttempts).toBe(1);

    const beforeExecutionState = emptyPlatform();
    const beforeExecutionHost = fixtureHost(beforeExecutionState);
    const publish = operation("publishPlatformOntology");
    const impact = await publish.inspectImpact!.inspect(beforeExecutionHost.host, [{ target: null, input: { args: [42] } }]);
    expect(impact?.basis).toBeTruthy();
    platformPublishHistory.error = new Error("operation store unavailable before dispatch");
    const refusedBeforeDispatch = await publish.execute(
      beforeExecutionHost.host, null, { args: [42] }, "intent-history-failed-before-dispatch", impact?.basis,
    );
    expect(refusedBeforeDispatch).toMatchObject({ kind: "refusal", code: "PLATFORM_ONTOLOGY_PUBLISH_HISTORY_UNAVAILABLE" });
    expect(beforeExecutionState.writeAttempts).toBe(0);
  });

  it("blocks an unsettled publish whose target cannot be identified instead of treating it as unrelated history", async () => {
    platformPublishHistory.rows.push({
      id: "opaque-unsettled", intent: {
        intentId: "opaque-unsettled", dispatched: true,
        operation: { handlerRef: "gewu.publishPlatformOntology" },
        outcome: { kind: "unknown", message: "legacy record without target" },
      },
    });
    const state = emptyPlatform();
    const { host } = fixtureHost(state);
    const preview = await inspectPlatformOntologyPublish(host, 42);
    expect(preview.attribution).toMatchObject({
      status: "incomplete",
      unsettled: { intentId: "opaque-unsettled", state: "unknown" },
    });
    expect(preview.plan.kind).toBe("blocked");
    expect(preview.blockers.some(item => item.code === "PLATFORM_ONTOLOGY_PUBLISH_UNSETTLED_UNRECOGNIZED")).toBe(true);
    await expect(confirmAndExecute(host, 42, "intent-after-opaque-unsettled"))
      .rejects.toMatchObject({ code: "PLATFORM_ONTOLOGY_PUBLISH_UNSETTLED_UNRECOGNIZED" });
    expect(state.writeAttempts).toBe(0);
  });
  it("ignores only the current dispatched intent during its own readback and still blocks an older unsettled publish", async () => {
    const state = emptyPlatform();
    const { host } = fixtureHost(state);
    const publish = operation("publishPlatformOntology");
    const impact = await publish.inspectImpact!.inspect(host, [{ target: null, input: { args: [42] } }]);
    const current = {
      id: "current-self", intent: {
        intentId: "current-self", dispatched: true,
        operation: { handlerRef: "gewu.publishPlatformOntology" },
        call: { input: { args: [42] } }, basis: impact?.basis, outcome: null,
      },
    };
    platformPublishHistory.rows.push(current, {
      id: "older-unknown", intent: {
        intentId: "older-unknown", dispatched: true,
        operation: { handlerRef: "gewu.publishPlatformOntology" },
        call: { input: { args: [42] } }, outcome: { kind: "unknown" },
      },
    });
    const blocked = await publish.execute(host, null, { args: [42] }, "current-self", impact?.basis);
    expect(blocked).toMatchObject({ kind: "refusal", code: "PLATFORM_ONTOLOGY_PUBLISH_UNSETTLED" });
    expect(state.writeAttempts).toBe(0);

    platformPublishHistory.rows = [current];
    const executed = await publish.execute(host, null, { args: [42] }, "current-self", impact?.basis);
    expect(executed).toMatchObject({ kind: "success", data: { result: {
      status: "executed", applied: true, attribution: { attributable: true },
    } } });
    expect(state.writeAttempts).toBe(1);
  });

  it("adds one incremental attribute through createAttribute and refuses to claim full constraints or platform version", async () => {
    const state = customerPlatform();
    const { host, calls } = fixtureHost(state);
    await seedOwnedObject(objectDraft("Customer", "客户", "客户对象", "v3.1"), "v3.1", "owned-customer");
    setDraft(42, incrementalAttributeDraft(), "v3.3");
    const preview = await inspectPlatformOntologyPublish(host, 42);
    expect(preview.plan.kind).toBe("create_attribute");
    expect(preview.diff.attributes.added.map(item => item.name)).toEqual(["tier"]);
    expect(preview.diff.attributes.modified).toEqual([]);
    expect(preview.constraints).toMatchObject({ status: "unknown", platformComparable: false, draftCount: 0 });
    expect(preview.counts).toMatchObject({ added: 1, modified: 0, removed: 0, constraintsUnknown: 0 });

    const outcome = await confirmAndExecute(host, 42, "intent-attribute-1");
    expect(outcome.kind).toBe("success");
    expect(calls.filter(call => call.method === "POST")[0]).toMatchObject({
      url: "/api/data-query/ontology/model/attribute/create",
      body: { className: "Customer", name: "tier", showName: "等级", type: "varchar", attrDesc: "客户等级", enable: true, businessKey: false, primaryKey: false },
    });
    expect(state.attributes.some(item => item.name === "tier")).toBe(true);
    expect((outcome.data as any).result.verification.platformReadback).toBe(true);
    expect((outcome.data as any).result.attribution).toMatchObject({
      attributable: true, definitionKeys: ["attribute:Customer.tier"],
    });
  });

  it("adds one incremental relationship only when both endpoints and fields are already formal definitions", async () => {
    const state: PlatformState = {
      objects: [
        { className: "Customer", showName: "客户", description: "客户" },
        { className: "Order", showName: "订单", description: "订单" },
      ],
      attributes: [
        { className: "Customer", name: "id", showName: "id", type: "varchar", description: "", enabled: true, primaryKey: true, businessKey: false, options: [], governance: { ...emptyGovernance } },
        { className: "Order", name: "id", showName: "id", type: "varchar", description: "", enabled: true, primaryKey: true, businessKey: false, options: [], governance: { ...emptyGovernance } },
      ],
      relationships: [], interfaceTypes: [], postBehavior: "apply", writeAttempts: 0, writeBodies: [], failReadsAfterWrite: false, countOverride: {},
    };
    const { host, calls } = fixtureHost(state);
    await seedOwnedObject(objectDraft("Customer", "客户", "客户", "v3.1"), "v3.1", "owned-rel-customer");
    await seedOwnedObject(objectDraft("Order", "订单", "订单", "v3.2"), "v3.2", "owned-rel-order");
    setDraft(42, incrementalRelationshipDraft(), "v3.4");
    const preview = await inspectPlatformOntologyPublish(host, 42);
    expect(preview.plan.kind).toBe("create_relationship");
    expect(preview.diff.relationships.added.map(item => item.relationship)).toEqual(["places"]);
    const outcome = await confirmAndExecute(host, 42, "intent-rel-1");
    expect(outcome.kind).toBe("success");
    expect(calls.filter(call => call.method === "POST")[0]).toMatchObject({
      url: "/api/data-query/ontology/model/relationship/create",
      body: { relationship: "places", fromclass: "Customer", toclass: "Order", desc: "客户下单", fromField: "", toField: "" },
    });
    expect(state.relationships).toHaveLength(1);
  });

  it("rejects non-contract 201 AttributeView and RelationshipView receipts without attributing the applied change", async () => {
    platformPublishHistory.rows.length = 0;
    platformPublishHistory.error = null;
    await seedOwnedObject(objectDraft("Customer", "客户", "客户对象", "v3.1"), "v3.1", "owned-receipt-customer");
    const attributeState = customerPlatform("apply-wrong-identity-201");
    const attributeHost = fixtureHost(attributeState);
    setDraft(42, incrementalAttributeDraft(), "v3.3");
    const attributeOutcome = await confirmAndExecute(attributeHost.host, 42, "intent-bad-attribute-view");
    expect(attributeOutcome.kind).toBe("unknown");
    expect(attributeOutcome.message).toContain("不能认定是本次写入成功");
    expect(attributeState.writeAttempts).toBe(1);
    expect(attributeState.attributes.some(item => item.name === "tier")).toBe(true);

    platformPublishHistory.rows.length = 0;
    platformPublishHistory.error = null;
    await seedOwnedObject(objectDraft("Customer", "客户", "客户", "v3.1"), "v3.1", "owned-receipt-rel-customer");
    await seedOwnedObject(objectDraft("Order", "订单", "订单", "v3.2"), "v3.2", "owned-receipt-rel-order");
    const relationshipState: PlatformState = {
      objects: [
        { className: "Customer", showName: "客户", description: "客户" },
        { className: "Order", showName: "订单", description: "订单" },
      ],
      attributes: [
        { className: "Customer", name: "id", showName: "id", type: "varchar", description: "", enabled: true, primaryKey: true, businessKey: false, options: [], governance: { ...emptyGovernance } },
        { className: "Order", name: "id", showName: "id", type: "varchar", description: "", enabled: true, primaryKey: true, businessKey: false, options: [], governance: { ...emptyGovernance } },
      ],
      relationships: [], interfaceTypes: [], postBehavior: "apply-missing-field-201",
      writeAttempts: 0, writeBodies: [], failReadsAfterWrite: false, countOverride: {},
    };
    const relationshipHost = fixtureHost(relationshipState);
    setDraft(42, incrementalRelationshipDraft(), "v3.4");
    const relationshipOutcome = await confirmAndExecute(relationshipHost.host, 42, "intent-bad-relationship-view");
    expect(relationshipOutcome.kind).toBe("unknown");
    expect(relationshipOutcome.message).toContain("不能认定是本次写入成功");
    expect(relationshipState.writeAttempts).toBe(1);
    expect(relationshipState.relationships).toHaveLength(1);
  });
  it("ignores reverse external-sync adoption snapshots and never turns them into deletion attribution", async () => {
    const state = emptyPlatform();
    state.objects.push({ className: "Legacy", showName: "旧对象", description: "仅平台存在" });
    const { host } = fixtureHost(state);
    governance.adoption.set(42, {
      id: 1, project_id: 7, ontology_id: 42, provider: "ontoplato", namespace: "ontoplato:7",
      last_applied_revision_id: 9, base_revision_id: 9,
    });
    governance.revisions.set("42:9", {
      id: 9, project_id: 7, ontology_id: 42, content_hash: "reverse-import-hash",
      snapshot: { classes: [{ entity_key: "Legacy", class_alias: "旧对象", description: "仅平台存在", attributes: [] }] },
    });
    const preview = await inspectPlatformOntologyPublish(host, 42);
    expect(preview.attribution).toMatchObject({ status: "unavailable", recordCount: 0 });
    expect(governance.calls.some(call => /external-sync|\/revisions\//.test(call.path))).toBe(false);
    expect(preview.diff.objects.removed).toEqual([]);
    expect(preview.diff.objects.unattributed.map(item => item.className)).toEqual(["Legacy"]);
    expect(preview.destructive).toBe(false);
    expect(preview.counts.unattributed).toBe(1);
    expect(preview.plan.kind).toBe("create_object");
    expect(preview.constraints).toMatchObject({ status: "unknown", platformComparable: false });
    expect(preview.limitations.join(" ")).toContain("正向发布");
  });

  it("attributes removals only from positive confirmations and blocks unattributed or conflicting same-name targets", async () => {
    await seedOwnedObject(objectDraft("Retired", "已退役", "已退役对象", "v3.1"), "v3.1", "owned-retired");
    const state = emptyPlatform();
    state.objects.push({ className: "Retired", showName: "已退役", description: "已退役对象" });
    state.attributes.push({
      className: "Retired", name: "id", showName: "id", type: "varchar", description: "",
      enabled: true, primaryKey: true, businessKey: false, options: [], governance: { ...emptyGovernance },
    });
    const { host } = fixtureHost(state);
    setDraft(42, documentDraft(), "v3.2");
    const owned = await inspectPlatformOntologyPublish(host, 42);
    expect(owned.attribution.status).toBe("verified");
    expect(owned.diff.objects.removed.map(item => item.className)).toEqual(["Retired"]);
    expect(owned.destructive).toBe(true);
    expect(owned.publishPlan.steps.map(step => step.kind)).toEqual(["create_object", "delete_object"]);
    expect(owned.plan.kind).toBe("create_object");
    expect(owned.publishPlan.mode).toBe("staged");
    expect(owned.publishPlan.destructive).toBe(true);
    expect(owned.blockers).toEqual([]);
    expect(state.writeAttempts).toBe(0);

    platformPublishHistory.rows.length = 0;
    platformPublishHistory.error = null;
    const unownedState = customerPlatform();
    const unownedHost = fixtureHost(unownedState);
    setDraft(42, incrementalAttributeDraft(), "v3.3");
    const unowned = await inspectPlatformOntologyPublish(unownedHost.host, 42);
    expect(unowned.plan.kind).toBe("blocked");
    expect(unowned.attribution.unverifiedMatched).toContain("object:Customer");
    expect(unowned.blockers.some(item => item.code === "PLATFORM_ONTOLOGY_TARGET_ATTRIBUTION_REQUIRED")).toBe(true);
    await expect(confirmAndExecute(unownedHost.host, 42, "intent-unowned-target"))
      .rejects.toMatchObject({ code: "PLATFORM_ONTOLOGY_TARGET_ATTRIBUTION_REQUIRED" });
    expect(unownedState.writeAttempts).toBe(0);

    platformPublishHistory.rows.length = 0;
    platformPublishHistory.error = null;
    governance.list = [...(Array.isArray(governance.list) ? governance.list : []),
      { id: 43, project_id: 7, version: "v3.1", status: "draft", namespace: "document_ontology" }];
    await seedOwnedObject(objectDraft("Customer", "客户", "客户对象", "v3.1"), "v3.1", "owned-customer-42", 42);
    await seedOwnedObject(objectDraft("Customer", "客户", "客户对象", "v3.1"), "v3.1", "owned-customer-43", 43);
    const contestedState = customerPlatform();
    const contestedHost = fixtureHost(contestedState);
    setDraft(42, incrementalAttributeDraft(), "v3.3");
    const contested = await inspectPlatformOntologyPublish(contestedHost.host, 42);
    expect(contested.attribution.conflictingKeys).toContain("object:Customer");
    expect(contested.plan.kind).toBe("blocked");
    expect(contested.blockers.some(item => item.code === "PLATFORM_ONTOLOGY_TARGET_ATTRIBUTION_CONFLICT")).toBe(true);
    expect(contestedState.writeAttempts).toBe(0);
  });

  it("blocks declared constraints instead of comparing them with an empty array", async () => {
    const draft = documentDraft();
    (draft.classes[0].attributes[0] as Record<string, unknown>).constraint_spec = { enum: ["A", "B"] };
    setDraft(42, draft, "v3.2");
    const { host } = fixtureHost(emptyPlatform());
    const preview = await inspectPlatformOntologyPublish(host, 42);
    expect(preview.constraints).toMatchObject({ status: "unknown", platformComparable: false, draftCount: 1 });
    expect(preview.counts.constraintsUnknown).toBe(1);
    expect(preview.diff).not.toHaveProperty("constraints");
    expect(preview.plan.kind).toBe("blocked");
    expect(preview.blockers.some(item => item.code === "PLATFORM_ONTOLOGY_CONSTRAINTS_UNSUPPORTED")).toBe(true);
    expect(preview.capability.available).toBe(false);
  });

  it("blocks duplicate technical identities, duplicate aliases, and incomplete visible lists without pretending they are deletions", async () => {
    const duplicateIdentity = emptyPlatform();
    duplicateIdentity.objects = [
      { className: "Legacy", showName: "旧对象一", description: "" },
      { className: "Legacy", showName: "旧对象二", description: "" },
    ];
    const duplicateHost = fixtureHost(duplicateIdentity);
    const duplicatePreview = await inspectPlatformOntologyPublish(duplicateHost.host, 42);
    expect(duplicatePreview.plan.kind).toBe("blocked");
    expect(duplicatePreview.blockers.some(item => item.code === "PLATFORM_ONTOLOGY_DUPLICATE_DEFINITION")).toBe(true);

    const duplicateAlias = emptyPlatform();
    duplicateAlias.objects = [
      { className: "LegacyOne", showName: "旧对象", description: "" },
      { className: "LegacyTwo", showName: "旧对象", description: "" },
    ];
    const aliasHost = fixtureHost(duplicateAlias);
    const aliasPreview = await inspectPlatformOntologyPublish(aliasHost.host, 42);
    expect(aliasPreview.plan.kind).toBe("blocked");
    expect(aliasPreview.blockers.some(item => item.code === "PLATFORM_ONTOLOGY_ALIAS_AMBIGUOUS")).toBe(true);

    const incomplete = emptyPlatform();
    incomplete.countOverride.objects = 1;
    const incompleteHost = fixtureHost(incomplete);
    const incompletePreview = await inspectPlatformOntologyPublish(incompleteHost.host, 42);
    expect(incompletePreview.platform.complete).toBe(false);
    expect(incompletePreview.plan.kind).toBe("blocked");
    expect(incompletePreview.diff.objects.removed).toEqual([]);
    expect(incompletePreview.blockers.some(item => item.code === "PLATFORM_ONTOLOGY_PLATFORM_DATA_INCOMPLETE")).toBe(true);
    expect(incompleteHost.calls.every(call => call.method === "GET")).toBe(true);
    incomplete.objects = [{ className: "Legacy", showName: "旧对象", description: "不完整可见列表" }];
    incomplete.countOverride.objects = 2;
    const partial = await inspectPlatformOntologyPublish(incompleteHost.host, 42);
    expect(partial.platform.complete).toBe(false);
    expect(partial.diff.objects.removed).toEqual([]);
    expect(partial.diff.objects.unattributed.map(item => item.className)).toEqual(["Legacy"]);
    expect(partial.attribution.status).toBe("unavailable");
  });

  it("refuses a stale or switched confirmation before posting and distinguishes a verified no-write refusal", async () => {
    const state = customerPlatform();
    const { host, calls } = fixtureHost(state);
    await seedOwnedObject(objectDraft("Customer", "客户", "客户对象", "v3.1"), "v3.1", "owned-stale-customer");
    setDraft(42, incrementalAttributeDraft(), "v3.3");
    const preview = await inspectPlatformOntologyPublish(host, 42);
    const pivotBasis = await operation("publishPlatformOntology").inspectImpact!.inspect(host, [{ target: null, input: { args: [42] } }]);
    expect(preview.plan.kind).toBe("create_attribute");
    expect(pivotBasis?.basis).toBeTruthy();

    const switched = await operation("publishPlatformOntology").execute(host, null, { args: [43] }, "intent-switched", pivotBasis?.basis);
    expect(switched.kind).toBe("refusal");
    expect(state.writeAttempts).toBe(0);

    setDraft(42, { ...incrementalAttributeDraft(), version: "v3.4" }, "v3.4");
    const stale = await operation("publishPlatformOntology").execute(host, null, { args: [42] }, "intent-stale", pivotBasis?.basis);
    expect(stale.kind).toBe("refusal");
    expect(state.writeAttempts).toBe(0);

    state.objects[0]!.showName = "客户（并发改名）";
    const conflict = await operation("publishPlatformOntology").execute(host, null, { args: [42] }, "intent-conflict", pivotBasis?.basis);
    expect(conflict.kind).toBe("refusal");
    expect(state.writeAttempts).toBe(0);
  });

  it("distinguishes an explicit refusal from unknown post-send outcomes and never retries", async () => {
    const refusedState = emptyPlatform("refuse-422");
    const refusedHost = fixtureHost(refusedState);
    const refused = await confirmAndExecute(refusedHost.host, 42, "intent-refused");
    expect(refused).toMatchObject({ kind: "refusal", code: "PLATFORM_ONTOLOGY_WRITE_REFUSED" });
    expect(refusedState.writeAttempts).toBe(1);
    expect(refusedState.objects).toHaveLength(0);

    for (const behavior of ["transport-error", "timeout-408", "server-error-500", "empty-201-no-apply", "apply-then-read-fail"] as const) {
      const state = emptyPlatform(behavior);
      const host = fixtureHost(state);
      const outcome = await confirmAndExecute(host.host, 42, `intent-${behavior}`);
      expect(outcome.kind).toBe("unknown");
      expect(outcome.message).toContain("不要重复提交");
      expect(state.writeAttempts).toBe(1);
    }

    platformPublishHistory.rows.push({
      id: "unknown-before-preview",
      intent: {
        intentId: "unknown-before-preview", dispatched: true,
        operation: { handlerRef: "gewu.publishPlatformOntology" },
        call: { input: { args: [42] } },
        outcome: { kind: "unknown", message: "transport outcome unknown" },
      },
    });
    const blockedState = emptyPlatform();
    const blockedHost = fixtureHost(blockedState);
    const blockedPreview = await inspectPlatformOntologyPublish(blockedHost.host, 42);
    expect(blockedPreview.attribution.unsettled).toMatchObject({ intentId: "unknown-before-preview", state: "unknown" });
    expect(blockedPreview.plan.kind).toBe("blocked");
    expect(blockedPreview.blockers.some(item => item.code === "PLATFORM_ONTOLOGY_PUBLISH_UNSETTLED")).toBe(true);
    await expect(confirmAndExecute(blockedHost.host, 42, "intent-blocked-by-unknown"))
      .rejects.toMatchObject({ code: "PLATFORM_ONTOLOGY_PUBLISH_UNSETTLED" });
    expect(blockedState.writeAttempts).toBe(0);

    const unknownState = emptyPlatform("apply-then-read-fail");
    const unknownHost = fixtureHost(unknownState);
    await expect(publishPlatformOntologyDefinition(unknownHost.host, 42, {}, "intent-missing-basis"))
      .rejects.toMatchObject({ status: 409 });
    expect(unknownState.writeAttempts).toBe(0);
  });

  it("keeps a delayed apply as unknown, then reports read-only match without a second POST or new attribution", async () => {
    const state = emptyPlatform("empty-201-no-apply");
    const { host } = fixtureHost(state);
    const publish = operation("publishPlatformOntology");
    const impact = await publish.inspectImpact!.inspect(host, [{ target: null, input: { args: [42] } }]);
    const first = await publish.execute(host, null, { args: [42] }, "intent-delayed-first", impact?.basis);
    expect(first.kind).toBe("unknown");
    expect(state.writeAttempts).toBe(1);
    state.objects.push({ className: "DocConcept", showName: "文档概念", description: "文档概念对象" });
    state.attributes.push({
      className: "DocConcept", name: "doc_id", showName: "doc_id", type: "varchar", description: "",
      enabled: true, primaryKey: true, businessKey: false, options: [], governance: { ...emptyGovernance },
    });
    const replay = await publish.execute(host, null, { args: [42] }, "intent-delayed-replay", impact?.basis);
    expect(replay).toMatchObject({ kind: "success", data: { result: {
      status: "already_synchronized", applied: false, attribution: { attributable: false, definitionKeys: [] },
    } } });
    expect((replay.data as any).result.message).toContain("不建立归属");
    expect(state.writeAttempts).toBe(1);
  });

  it("treats 5xx after platform state changed as unknown rather than success or no-write", async () => {
    const state = emptyPlatform("apply-then-500");
    const host = fixtureHost(state);
    const outcome = await confirmAndExecute(host.host, 42, "intent-500-after-apply");
    expect(outcome.kind).toBe("unknown");
    expect(outcome.message).toContain("不能认定是本次写入成功");
    expect(state.writeAttempts).toBe(1);
    expect(state.objects.map(item => item.className)).toEqual(["DocConcept"]);

    const directState = emptyPlatform("apply-then-500");
    const direct = fixtureHost(directState);
    const basis = (await inspectPlatformOntologyPublish(direct.host, 42)).basis;
    const directError = await publishPlatformOntologyDefinition(direct.host, 42, basis, "direct-500").catch(error => error);
    expect(directError).toMatchObject({
      code: "PLATFORM_ONTOLOGY_PUBLISH_OUTCOME_UNKNOWN",
      details: { matched: true, attributable: false, verificationPending: true },
    });
    expect((directError as any).details.verifiedNotApplied).toBeUndefined();
    expect(directState.writeAttempts).toBe(1);
  });

  it("blocks consecutive clicks after a readback failure and never sends a second POST", async () => {
    const state = emptyPlatform("apply-then-read-fail");
    const { host } = fixtureHost(state);
    const publish = operation("publishPlatformOntology");
    const impact = await publish.inspectImpact!.inspect(host, [{ target: null, input: { args: [42] } }]);
    const first = await publish.execute(host, null, { args: [42] }, "intent-readback-fail-1", impact?.basis);
    expect(first.kind).toBe("unknown");
    expect(state.writeAttempts).toBe(1);
    expect(state.objects.map(item => item.className)).toEqual(["DocConcept"]);
    platformPublishHistory.rows.push({
      id: "intent-readback-fail-1", intent: {
        intentId: "intent-readback-fail-1", dispatched: true,
        operation: { handlerRef: "gewu.publishPlatformOntology" },
        call: { input: { args: [42] } }, basis: impact?.basis,
        outcome: { kind: "unknown", message: "回读暂不可用" },
      },
    });
    state.failReadsAfterWrite = false;
    const second = await publish.execute(host, null, { args: [42] }, "intent-readback-fail-2", impact?.basis);
    expect(second).toMatchObject({ kind: "refusal", code: "PLATFORM_ONTOLOGY_PUBLISH_ACTIVE_PLAN" });
    expect(second.message).toContain("不会自动重放");
    expect(state.writeAttempts).toBe(1);
  });

  it("treats a timeout followed by visible target state as matched but not attributable", async () => {
    const base = fixtureHost(emptyPlatform("apply"));
    let posts = 0;
    const host = {
      ...base.host,
      async request(url: string, init?: RequestInit) {
        if (init?.method === "POST") {
          posts += 1;
          await base.host.request(url, init ?? {});
          throw new TypeError("timeout after platform applied");
        }
        return base.host.request(url, init ?? {});
      },
    } as unknown as PanelOperationHost;
    const outcome = await confirmAndExecute(host, 42, "intent-timeout-after-apply");
    expect(outcome.kind).toBe("unknown");
    expect(outcome.message).toContain("不能认定是本次写入成功");
    expect(posts).toBe(1);
    expect(base.host).toBeTruthy();
    expect(base.calls.filter(call => call.method === "POST")).toHaveLength(1);
  });

  it("atomically claims a plan so concurrent identical confirmations dispatch only one write", async () => {
    const shared = emptyPlatform();
    const { host, calls } = fixtureHost(shared);
    const publish = operation("publishPlatformOntology");
    const impact = await publish.inspectImpact!.inspect(host, [{ target: null, input: { args: [42] } }]);
    const results = await Promise.all([
      publish.execute(host, null, { args: [42] }, "intent-race-a", impact?.basis),
      publish.execute(host, null, { args: [42] }, "intent-race-b", impact?.basis),
    ]);
    expect(calls.filter(call => call.method === "POST")).toHaveLength(1);
    expect(shared.writeAttempts).toBe(1);
    expect(results.filter(item => item.kind === "success")).toHaveLength(1);
    expect(results.filter(item => item.kind === "refusal" && item.code === "PLATFORM_ONTOLOGY_PUBLISH_IN_FLIGHT")).toHaveLength(1);
    expect(shared.objects.map(item => item.className)).toEqual(["DocConcept"]);
  });

  it("routes both fused entrypoint bridges through the named server operations and rejects empty receipts", async () => {
    const stateModeling = emptyPlatform();
    const modelingFixture = fixtureHost(stateModeling);
    const modelingCalls: string[] = [];
    let modelingPreview: any = null;
    let modelingResult: any = null;
    const previewOperation = gewuOperations.find(item => item.handlerRef === "gewu.previewPlatformOntologyPublish") as unknown as {
      execute: (host: PanelOperationHost, call: { input: { args: unknown[] } }) => Promise<{ kind: string; value?: unknown }>;
    };
    const modelingBridge = {
      async previewPlatformOntologyPublish(ontologyId: number) {
        modelingCalls.push("preview");
        const reply = await previewOperation.execute(modelingFixture.host, { input: { args: [ontologyId] } });
        if (reply.kind !== "json") throw new Error("预览未返回结构化结果");
        modelingPreview = reply.value;
        return reply.value;
      },
      async publishPlatformOntology(ontologyId: number) {
        modelingCalls.push("publish");
        const publish = operation("publishPlatformOntology");
        const impact = await publish.inspectImpact!.inspect(modelingFixture.host, [{ target: null, input: { args: [ontologyId] } }]);
        const receipt = await publish.execute(modelingFixture.host, null, { args: [ontologyId] }, "intent-modeling", impact?.basis);
        if (receipt.kind !== "success") throw new Error(String(receipt.message || "写入未成功"));
        modelingResult = (receipt.data as { result: unknown }).result;
        return modelingResult;
      },
    };
    const modelingOutcome = await publishPlatformOntologyThroughBridge(modelingBridge, { ontologyId: 42 });
    expect(modelingOutcome).toMatchObject({ status: "executed", blocked: false });
    expect(modelingCalls).toEqual(["preview", "publish"]);
    expect(stateModeling.writeAttempts).toBe(1);

    const stateSync = emptyPlatform();
    const syncFixture = fixtureHost(stateSync);
    const syncCalls: string[] = [];
    const syncWriteArguments: unknown[] = [];
    const syncMember = {
      key: "sync",
      instance: {
        operationIdOf(_key: string, name: string) { return `sync.${name}`; },
        async readOperation(operationId: string, request: { input: { args: unknown[] } }) {
          syncCalls.push(operationId);
          const preview = gewuOperations.find(item => item.handlerRef === "gewu.previewPlatformOntologyPublish") as unknown as {
            execute: (host: PanelOperationHost, call: { input: { args: unknown[] } }) => Promise<unknown>;
          };
          return preview.execute(syncFixture.host, request);
        },
        async writeOperation(operationId: string, request: { call: { target: null; input: { args: unknown[] } } }) {
          syncCalls.push(operationId);
          syncWriteArguments.push(request.call.input.args);
          const publish = operation("publishPlatformOntology");
          const impact = await publish.inspectImpact!.inspect(syncFixture.host, [request.call]);
          const receipt = await publish.execute(syncFixture.host, null, request.call.input, "intent-sync", impact?.basis);
          return { decision: "confirm", response: { kind: "dispatched", outcome: receipt } };
        },
      },
    };
    const writeResultData = (result: { decision?: string; response?: { kind?: string; outcome?: Record<string, unknown> } } | null) => {
      if (!result || result.decision !== "confirm" || result.response?.kind !== "dispatched") throw new Error("发布已取消或未派发");
      const outcome = result.response.outcome;
      if (outcome?.kind !== "success") throw new Error(String(outcome?.message || "发布未完成"));
      return (outcome.data as { result: unknown }).result;
    };
    const syncOutcome = await publishPlatformOntologyThroughBridge(createSyncPlatformOntologyBridge(syncMember, writeResultData), { ontologyId: 42 });
    expect(syncOutcome).toMatchObject({ status: "executed", blocked: false });
    expect(syncCalls).toEqual(["sync.previewPlatformOntologyPublish", "sync.publishPlatformOntology"]);
    expect(syncWriteArguments).toEqual([[42, { action: "start", expectedBasisDigest: expect.stringMatching(/^[a-f0-9]{64}$/) }]]);
    expect(stateSync.writeAttempts).toBe(1);

    expect(modelingPreview?.basis?.ontologyId).toBe(42);
    await expect(publishPlatformOntologyThroughBridge({
      async previewPlatformOntologyPublish() { return modelingPreview; },
      async publishPlatformOntology() { return null; },
    }, { ontologyId: 42 })).rejects.toMatchObject({ code: "PLATFORM_ONTOLOGY_PUBLISH_EMPTY_RECEIPT" });
    await expect(publishPlatformOntologyThroughBridge({
      async previewPlatformOntologyPublish() { return {}; },
      async publishPlatformOntology() { throw new Error("must not write"); },
    }, { ontologyId: 42 })).rejects.toMatchObject({ code: "PLATFORM_ONTOLOGY_PUBLISH_INVALID_PREVIEW" });
    await expect(publishPlatformOntologyThroughBridge({
      async previewPlatformOntologyPublish() { return { ...modelingPreview, basis: null }; },
      async publishPlatformOntology() { throw new Error("must not write"); },
    }, { ontologyId: 42 })).rejects.toMatchObject({ code: "PLATFORM_ONTOLOGY_PUBLISH_INVALID_PREVIEW" });
    await expect(publishPlatformOntologyThroughBridge({
      async previewPlatformOntologyPublish() { return { ...modelingPreview, ontologyId: 43 }; },
      async publishPlatformOntology() { throw new Error("must not write"); },
    }, { ontologyId: 42 })).rejects.toMatchObject({ code: "PLATFORM_ONTOLOGY_PUBLISH_INVALID_PREVIEW" });
    await expect(publishPlatformOntologyThroughBridge({
      async previewPlatformOntologyPublish() { return { ...modelingPreview, plan: null }; },
      async publishPlatformOntology() { throw new Error("must not write"); },
    }, { ontologyId: 42 })).rejects.toMatchObject({ code: "PLATFORM_ONTOLOGY_PUBLISH_INVALID_PREVIEW" });
    await expect(publishPlatformOntologyThroughBridge({
      async previewPlatformOntologyPublish() { return modelingPreview; },
      async publishPlatformOntology() { return { ...modelingResult, attribution: { ...modelingResult.attribution, attributable: false } }; },
    }, { ontologyId: 42 })).rejects.toMatchObject({ code: "PLATFORM_ONTOLOGY_PUBLISH_UNVERIFIED" });
    const partial = await publishPlatformOntologyThroughBridge({
      async previewPlatformOntologyPublish() { return modelingPreview; },
      async publishPlatformOntology() { return {
        ...modelingResult,
        verification: { ...modelingResult.verification, complete: false },
      }; },
    }, { ontologyId: 42 });
    expect(partial).toMatchObject({
      status: "partial",
      warning: { code: "PLATFORM_ONTOLOGY_PUBLISH_PARTIAL" },
    });
    const matched = await publishPlatformOntologyThroughBridge({
      async previewPlatformOntologyPublish() { return modelingPreview; },
      async publishPlatformOntology() { return {
        status: "already_synchronized", applied: false,
        projectId: modelingPreview.projectId, ontologyId: modelingPreview.ontologyId,
        planHash: modelingPreview.publishPlan.hash, sourceVersion: modelingPreview.sourceVersion,
        verification: { platformReadback: true, complete: true, sourceReadback: true },
        attribution: { attributable: false, definitionKeys: [], basisDigest: modelingPreview.basis.basisDigest },
      }; },
    }, { ontologyId: 42 });
    expect(matched.status).toBe("already_synchronized");
    expect(matched.message).toContain("不建立归属");
    let generation = 1;
    let resolveStale!: (value: unknown) => void;
    let publishCalls = 0;
    const stalePreview = new Promise(resolve => { resolveStale = resolve; });
    const staleCall = publishPlatformOntologyThroughBridge({
      async previewPlatformOntologyPublish() { return stalePreview; },
      async publishPlatformOntology() { publishCalls += 1; return null; },
    }, { ontologyId: 42, isCurrent: () => generation === 1 });
    generation = 2;
    generation = 3;
    resolveStale(modelingPreview);
    await expect(staleCall).rejects.toMatchObject({ code: "PLATFORM_ONTOLOGY_CONTEXT_CHANGED" });
    expect(publishCalls).toBe(0);
    await expect(publishPlatformOntologyThroughBridge(modelingBridge, {})).rejects.toMatchObject({ code: "PLATFORM_ONTOLOGY_SELECTION_REQUIRED" });
    platformPublishHistory.rows.length = 0;
    platformPublishHistory.error = null;
  });
  it("distinguishes pre-dispatch and post-dispatch context changes and retains the returned receipt without claiming no write", async () => {
    const fixture = fixtureHost(emptyPlatform());
    setDraft(42, documentDraft(), "v3.2");
    const preview = await inspectPlatformOntologyPublish(fixture.host, 42);
    expect(preview.plan.kind).toBe("create_object");

    let generation = 1;
    let publishCalls = 0;
    let resolveWrite!: (value: unknown) => void;
    let writeStartedResolve!: () => void;
    const writeStarted = new Promise<void>(resolve => { writeStartedResolve = resolve; });
    const pendingWrite = new Promise(resolve => { resolveWrite = resolve; });
    const call = publishPlatformOntologyThroughBridge({
      async previewPlatformOntologyPublish() { return preview; },
      async publishPlatformOntology() {
        publishCalls += 1;
        writeStartedResolve();
        return pendingWrite;
      },
    }, { ontologyId: 42, isCurrent: () => generation === 1 });
    await writeStarted;
    generation = 2;
    generation = 3;
    const returned = {
      status: "executed", applied: true,
      verification: { platformReadback: true, complete: true, sourceReadback: true },
      attribution: { attributable: true, definitionKeys: ["object:DocConcept", "attribute:DocConcept.doc_id"], basisDigest: preview.basis?.basisDigest },
    };
    resolveWrite(returned);
    const error = await call.catch((reason: unknown) => reason) as { code?: string; message?: string; details?: Record<string, unknown> };
    expect(error.code).toBe("PLATFORM_ONTOLOGY_CONTEXT_CHANGED_AFTER_DISPATCH");
    expect(error.message).not.toContain("未写入");
    expect(error.message).toContain("不能证明本次没有写入");
    expect(error.details).toMatchObject({ dispatched: true, ontologyId: 42 });
    expect(error.details?.result).toBe(returned);
    expect(publishCalls).toBe(1);

    const preDispatchError = await publishPlatformOntologyThroughBridge({
      async previewPlatformOntologyPublish() { return preview; },
      async publishPlatformOntology() { throw new Error("must not write"); },
    }, { ontologyId: 42, isCurrent: () => false }).catch((reason: unknown) => reason) as { code?: string; message?: string };
    expect(preDispatchError.code).toBe("PLATFORM_ONTOLOGY_CONTEXT_CHANGED");
    expect(preDispatchError.message).toContain("未写入任何内容");
  });
  it("merges structured additions in one JSONRule write through the sync bridge, then no-ops", async () => {
    const { host, state, submit, raw } = ruleFixture();
    const source = structuredDraft();
    const copy = structuredClone(source);
    setDraft(42, source);
    const preview = await inspectPlatformOntologyPublish(host, 42);
    expect(preview.blockers).toEqual([]);
    expect(preview.publishPlan.steps).toHaveLength(1);
    expect(preview.publishPlan.steps[0]).toMatchObject({ kind: "append_json_rule", destructive: false });
    expect(preview.publishPlan.definitionKeys).not.toContain("object:Customer");
    expect(preview.publishPlan.definitionKeys).toHaveLength(8);
    const args = [42, { action: "start", expectedBasisDigest: preview.basis!.basisDigest }];
    const impact = await operation("publishPlatformOntology").inspectImpact!.inspect(host, [{ target: null, input: { args } }]);
    expect(impact?.directHumanAction).toBe(true);
    expect(submit).not.toHaveBeenCalled();
    const bridge = await productionSyncPublishBridge(host);
    const first = await publishPlatformOntologyThroughBridge(bridge, { ontologyId: 42 });
    expect(first.status).toBe("executed");
    expect(submit).toHaveBeenCalledTimes(1);
    const rule = submit.mock.calls[0]![0];
    expect(rule.classList).toEqual(["Customer", "Slip", "Batch"]);
    expect(rule.classDefs[0]).toMatchObject({ name: "Customer", classToCard: true });
    expect(rule.classDefs[1].attrs.map((a: any) => a.type)).toEqual(["varchar", "double", "double"]);
    expect(rule.classDefs[1].attrs[0]).toMatchObject({ showName: "唯一标识", primaryKey: true });
    expect(rule.classDefs[2].attrs).toHaveLength(1);
    expect(rule.relationshipDefs.edge_0.fromField).toBeUndefined();
    expect(raw.relationship_rule).toMatchObject({ edge_0: { fromField: null, toField: null } });
    expect(rule.relationshipDefs.edge_0.desc).not.toBe(rule.relationshipDefs.edge_1.desc);
    expect((await publishPlatformOntologyThroughBridge(bridge, { ontologyId: 42 })).status).toBe("noop");
    expect(submit).toHaveBeenCalledTimes(1);
    expect(state.writeAttempts).toBe(0);
    expect(source).toEqual(copy);
  });

  it("distinguishes a matching current JSONRule from an unknown receipt without changing history or retrying", async () => {
    const { host, raw, submit, reads } = ruleFixture();
    setDraft(42, structuredDraft());
    // Hide only the post-write rule read, leaving the Java success and actual rule intact.
    const read = reads.getMockImplementation()!;
    reads.mockImplementation(() => submit.mock.calls.length ? jsonResponse({}, 503) : read());
    const bridge = await productionSyncPublishBridge(host);
    await expect(publishPlatformOntologyThroughBridge(bridge, { ontologyId: 42 }))
      .rejects.toMatchObject({ outcomeKind: "unknown" });
    const original = structuredClone(platformPublishHistory.rows);
    expect(original).toHaveLength(1);
    expect((await inspectPlatformOntologyPublish(host, 42)).currentRuleMatches).toBeUndefined();
    reads.mockImplementation(read);
    const result = await publishPlatformOntologyThroughBridge(bridge, { ontologyId: 42 });
    expect(result).toMatchObject({ status: "blocked", preview: {
      currentRuleMatches: true, basis: null, zeroWrites: true, capability: { available: false },
      activePublish: { status: "unknown", canResume: false }, attribution: { recordCount: 0, definitionKeyCount: 0 },
    } });
    raw.datasetdesc = "unrelated metadata changed";
    expect((await inspectPlatformOntologyPublish(host, 42)).currentRuleMatches).toBeUndefined();
    expect(platformPublishHistory.rows).toEqual(original);
    expect(submit).toHaveBeenCalledTimes(1);
  });

  it("only appends independent new definitions after an unknown receipt, including successive batches", async () => {
    const { host, raw, submit, reads } = ruleFixture();
    const source = structuredDraft();
    setDraft(42, source);
    const read = reads.getMockImplementation()!;
    reads.mockImplementation(() => submit.mock.calls.length ? jsonResponse({}, 503) : read());
    const bridge = await productionSyncPublishBridge(host);
    await expect(publishPlatformOntologyThroughBridge(bridge, { ontologyId: 42 })).rejects.toMatchObject({ outcomeKind: "unknown" });
    const original = structuredClone(platformPublishHistory.rows[0]);
    for (const name of ["Parcel", "Store"]) {
      source.classes.push({ ...source.classes[1]!, entity_id: source.classes.length + 1, class_name: name, entity_key: name });
      setDraft(42, source);
      if (name === "Parcel") {
        expect((await inspectPlatformOntologyPublish(host, 42)).basis).toBeNull();
        reads.mockImplementation(read);
        const lost = structuredClone(source);
        lost.relationships.pop();
        setDraft(42, lost);
        expect((await inspectPlatformOntologyPublish(host, 42)).basis).toBeNull();
        const edited = structuredClone(source);
        edited.classes[1]!.attributes[0]!.data_type = "integer";
        setDraft(42, edited);
        expect((await inspectPlatformOntologyPublish(host, 42)).basis).toBeNull();
        setDraft(42, source);
        const owner = host.executor.owner;
        const user = owner.userId;
        owner.userId = "someone-else";
        expect((await inspectPlatformOntologyPublish(host, 42)).basis).toBeNull();
        owner.userId = user;
        platformPublishHistory.rows.push(structuredClone(original!));
        expect((await inspectPlatformOntologyPublish(host, 42)).basis).toBeNull();
        platformPublishHistory.rows.pop();
      }
      raw.datasetdesc = "unrelated change";
      expect((await inspectPlatformOntologyPublish(host, 42)).basis).toBeNull();
      raw.datasetdesc = "existing";
      const preview = await inspectPlatformOntologyPublish(host, 42);
      expect(preview.blockers).toEqual([]);
      expect(preview.publishPlan.unknownAppendWitness).toMatch(/^[a-f0-9]{64}$/);
      expect(preview.publishPlan.definitionKeys.sort()).toEqual(["attribute:" + name + ".code", "object:" + name]);
      expect((await publishPlatformOntologyThroughBridge(bridge, { ontologyId: 42 })).status).toBe("executed");
      const after = await inspectPlatformOntologyPublish(host, 42);
      expect(after.currentRuleMatches).toBe(true);
      expect(after.attribution.recordCount).toBe(source.classes.length - 2);
      expect(after.attribution.unverifiedMatched).toContain("object:Slip");
      expect(platformPublishHistory.rows[0]).toEqual(original);
      expect(submit).toHaveBeenCalledTimes(source.classes.length - 1);
    }
  });

  it("compares only exact startup reference pairs for newly appended classes without resolving an unknown receipt", async () => {
    const { host, raw, state, submit, reads } = ruleFixture();
    const mention = "episteme_mention";
    (raw.classlist as string[]).push(mention);
    (raw.classDef as JsonObject[]).push({ className: mention, showName: "知识提及", classDesc: "", attrs: [] });
    state.objects.push({ className: mention, showName: "知识提及", description: "" });
    setDraft(42, structuredDraft());
    const read = reads.getMockImplementation()!;
    reads.mockImplementation(() => submit.mock.calls.length ? jsonResponse({}, 503) : read());
    const bridge = await productionSyncPublishBridge(host);
    await expect(publishPlatformOntologyThroughBridge(bridge, { ontologyId: 42 })).rejects.toMatchObject({ outcomeKind: "unknown" });
    const history = structuredClone(platformPublishHistory.rows);
    reads.mockImplementation(read);
    const classes = raw.classDef as Array<{ className: string; attrs: JsonObject[] }>;
    const attrs = classes.find(c => c.className === mention)!.attrs;
    for (const name of ["Slip", "Batch"]) {
      const field = "ref_" + createHash("sha256").update(name).digest("hex").slice(0, 16);
      const key = "episteme_business_" + field;
      const label = state.objects.find(c => c.className === name)!.showName || name;
      const attr = { name: field, showName: "关联" + label, type: "varchar", attrDesc: null, bizzkey: null, enable: true, primaryKey: false };
      attrs.push(attr);
      state.attributes.push({ ...attr, className: mention, enabled: true, description: "", businessKey: false, governance: emptyGovernance, options: [] });
      const edge = { fromField: field, toField: "id", desc: "知识提及关联" + label };
      (raw.relationship_rule as JsonObject)[key] = { ...edge, fromclass: mention, toclass: name, fromdesc: "", todesc: "" };
      state.relationships.push({ ...edge, fromClass: mention, toClass: name, relationship: key, description: edge.desc,
        owner: "", synonyms: "", designDecisions: "" });
    }
    const before = structuredClone(raw);
    const result = await publishPlatformOntologyThroughBridge(bridge, { ontologyId: 42 });
    expect(result).toMatchObject({ status: "blocked", preview: { currentRuleMatches: true, basis: null, zeroWrites: true,
      activePublish: { status: "unknown", canResume: false }, capability: { available: false }, attribution: { recordCount: 0 } } });
    expect(raw).toEqual(before);
    const fresh = structuredDraft();
    fresh.classes.push({ ...fresh.classes[1]!, entity_id: 3, entity_key: "Parcel", class_name: "Parcel" });
    setDraft(42, fresh);
    const preview = await inspectPlatformOntologyPublish(host, 42);
    expect(preview.blockers).toEqual([]);
    expect(preview.publishPlan.definitionKeys).toEqual(["object:Parcel", "attribute:Parcel.code"]);
    expect(preview.attribution.recordCount).toBe(0);
    raw.datasetdesc = "unrelated change";
    expect((await inspectPlatformOntologyPublish(host, 42)).basis).toBeNull();
    setDraft(42, structuredDraft());
    expect((await inspectPlatformOntologyPublish(host, 42)).currentRuleMatches).toBeUndefined();
    raw.datasetdesc = before.datasetdesc;
    const relation = state.relationships.pop()!;
    const rules = raw.relationship_rule as JsonObject;
    const saved = rules[relation.relationship];
    delete rules[relation.relationship];
    expect((await inspectPlatformOntologyPublish(host, 42)).currentRuleMatches).toBeUndefined();
    state.relationships.push(relation);
    rules[relation.relationship] = saved;
    expect((await inspectPlatformOntologyPublish(host, 42)).currentRuleMatches).toBe(true);
    attrs[0]!.options = ["non-system"];
    state.attributes.find(a => a.name === attrs[0]!.name)!.options = ["non-system"];
    expect((await inspectPlatformOntologyPublish(host, 42)).currentRuleMatches).toBeUndefined();
    expect(platformPublishHistory.rows).toEqual(history);
    expect(submit).toHaveBeenCalledTimes(1);
  });

  it("does not normalize one-sided join metadata or unrelated drift after a successful JSONRule receipt", async () => {
    for (const drift of [
      (raw: any) => { delete raw.relationship_rule.edge_0.fromField; },
      (raw: any) => { raw.relationship_rule.edge_0.fromField = "id"; },
      (raw: any) => { raw.datasetdesc = "changed"; },
    ]) {
      resetPublishHistory();
      const { host, raw, submit, reads } = ruleFixture();
      setDraft(42, structuredDraft());
      const read = reads.getMockImplementation()!;
      reads.mockImplementation(() => {
        if (submit.mock.calls.length) drift(raw);
        return read();
      });
      await expect(publishPlatformOntologyThroughBridge(await productionSyncPublishBridge(host), { ontologyId: 42 }))
        .rejects.toMatchObject({ outcomeKind: "unknown" });
      expect((await inspectPlatformOntologyPublish(host, 42)).currentRuleMatches).toBeUndefined();
      expect(submit).toHaveBeenCalledTimes(1);
    }
  });

  it("never discards unsupported metadata, explicit precision, validation constraints or real joins", async () => {
    for (const change of [
      (s: any) => { s.classes[0].attributes[1].precision = 12; },
      (s: any) => { s.classes[0].attributes[1].constraint_spec.enum = [0, 1]; },
      (s: any) => { s.relationships[0].relationship_definition.match = { field: "code" }; },
      (s: any) => { s.classes[0].identity_rule.custom = true; },
      (_: any, raw: any) => { raw.classDef[0].owner = "owner"; },
    ]) {
      const { host, raw, submit } = ruleFixture();
      const draft = structuredDraft();
      change(draft, raw);
      setDraft(42, draft);
      expect((await inspectPlatformOntologyPublish(host, 42)).plan.kind).toBe("blocked");
      expect(submit).not.toHaveBeenCalled();
    }
  });

  it("binds existing rule metadata to inspection and rejects drift or a negative HTTP 200 receipt", async () => {
    const { host, raw, submit } = ruleFixture();
    setDraft(42, structuredDraft());
    const preview = await inspectPlatformOntologyPublish(host, 42);
    raw.datasetdesc = "changed outside the visible definitions";
    const publish = operation("publishPlatformOntology");
    const args = [42, { action: "start", expectedBasisDigest: preview.basis!.basisDigest }];
    await expect(publish.inspectImpact!.inspect(host, [{ target: null, input: { args } }])).rejects.toMatchObject({ code: "PLATFORM_ONTOLOGY_PUBLISH_BASIS_CHANGED" });
    expect(submit).not.toHaveBeenCalled();
    submit.mockImplementationOnce(() => jsonResponse({ success: false }));
    await expect(publishPlatformOntologyThroughBridge(await productionSyncPublishBridge(host), { ontologyId: 42 }))
      .rejects.toMatchObject({ code: "PLATFORM_ONTOLOGY_WRITE_REFUSED" });
    expect(submit).toHaveBeenCalledTimes(1);
  });

  it("publishes a pure-document multi-object, multi-attribute, multi-relationship ontology step by step, then increments and stays idempotent", async () => {
    const state = emptyPlatform();
    const { host, calls } = fixtureHost(state);
    setDraft(42, multiObjectDocumentDraft(), "v4.0");
    const publish = operation("publishPlatformOntology");
    const impact = await publish.inspectImpact!.inspect(host, [{ target: null, input: { args: [42] } }]);
    const basis = impact?.basis as Record<string, any>;
    expect(basis.publishPlan.mode).toBe("staged");
    expect(basis.publishPlan.steps.map((step: any) => step.kind)).toEqual([
      "create_object", "create_object", "create_attribute", "create_attribute", "create_relationship",
    ]);
    expect(basis.publishPlan.steps[4].dependsOn).toEqual(expect.arrayContaining([
      basis.publishPlan.steps[0].id, basis.publishPlan.steps[1].id,
    ]));
    expect(state.writeAttempts).toBe(0);

    const first = await publish.execute(host, null, { args: [42] }, "intent-multi-first", basis);
    expect(first.kind).toBe("success");
    const result = (first.data as any).result;
    expect(result).toMatchObject({
      status: "executed", applied: true,
      verification: { complete: true, platformReadback: true, sourceReadback: true, constraintsVerified: false, platformVersionVerified: false },
      planState: { status: "completed", completedCount: 5, totalCount: 5, failedStepId: null, unknownStepIds: [] },
      attribution: { attributable: true },
    });
    expect(new Set(result.attribution.definitionKeys)).toEqual(new Set([
      "object:DocA", "attribute:DocA.doc_a_id", "attribute:DocA.title",
      "object:DocB", "attribute:DocB.doc_b_id", "attribute:DocB.code", "relationship:references",
    ]));
    expect(calls.filter(call => call.method === "POST").map(call => new URL(call.url, "http://localhost").pathname)).toEqual([
      "/api/data-query/ontology/model/object-type/create",
      "/api/data-query/ontology/model/object-type/create",
      "/api/data-query/ontology/model/attribute/create",
      "/api/data-query/ontology/model/attribute/create",
      "/api/data-query/ontology/model/relationship/create",
    ]);
    expect(state.objects.map(item => item.className).sort()).toEqual(["DocA", "DocB"]);
    expect(state.attributes).toHaveLength(4);
    expect(state.relationships.map(item => item.relationship)).toEqual(["references"]);
    expect(calls.some(call => /publish-current|onn-sync|sync-runs|admin\/setSchema|analytics-semantics/.test(call.url))).toBe(false);
    const storedProgress = platformPublishHistory.progressById.get("intent-multi-first") as any;
    expect(storedProgress).toMatchObject({
      planHash: basis.publishPlan.hash, action: "start", attempt: 0, status: "completed",
      platformVersion: { available: false, digest: result.verification.platformDigestAfter },
    });
    expect(storedProgress.completed).toHaveLength(5);
    expect(storedProgress.completed.every((item: any) => /^[a-f0-9]{64}$/.test(item.requestKey) && item.verifiedBy === "receipt")).toBe(true);

    const beforeReplayPosts = calls.filter(call => call.method === "POST").length;
    const replay = await publish.execute(host, null, { args: [42] }, "intent-multi-replay", basis);
    expect(replay).toMatchObject({ kind: "success", data: { result: { status: "already_synchronized", applied: false } } });
    expect(calls.filter(call => call.method === "POST")).toHaveLength(beforeReplayPosts);

    persistAttempt("intent-multi-first", basis, first, [42]);
    const incremental = multiObjectDocumentDraft();
    incremental.version = "v4.1";
    incremental.classes[0].attributes.push({
      attr_key: "summary", name: "summary", alias: "摘要", name_zh: "摘要", name_en: "summary",
      data_type: "varchar", enabled: true, required: false, description: "文档摘要", governance_spec: {},
    });
    setDraft(42, incremental, "v4.1");
    const incrementalPreview = await inspectPlatformOntologyPublish(host, 42);
    expect(incrementalPreview.publishPlan.mode).toBe("staged");
    expect(incrementalPreview.publishPlan.steps.map(step => step.kind)).toEqual(["create_attribute"]);
    const incrementalOutcome = await confirmAndExecute(host, 42, "intent-multi-increment");
    expect(incrementalOutcome.kind).toBe("success");
    expect(state.attributes.filter(item => item.name === "summary")).toHaveLength(1);
    expect(calls.filter(call => call.method === "POST")).toHaveLength(beforeReplayPosts + 1);
  });

  it("keeps definition-level ownership across incremental and unrelated ontology publishes, but drops it after external modification or recreation", async () => {
    resetPublishHistory();
    const state = customerPlatform();
    const { host, calls } = fixtureHost(state);
    await seedOwnedObject(objectDraft("Customer", "客户", "客户对象", "v3.1"), "v3.1", "owned-history-initial");
    const publish = operation("publishPlatformOntology");

    setDraft(42, incrementalAttributeDraft(), "v3.3");
    const firstImpact = await publish.inspectImpact!.inspect(host, [{ target: null, input: { args: [42] } }]);
    const first = await publish.execute(host, null, { args: [42] }, "intent-ownership-first", firstImpact?.basis);
    expect(first.kind).toBe("success");
    persistAttempt("intent-ownership-first", firstImpact?.basis, first, [42]);
    expect(state.attributes.some(item => item.className === "Customer" && item.name === "tier")).toBe(true);

    const secondDraft = incrementalAttributeDraft() as any;
    secondDraft.version = "v3.4";
    secondDraft.classes[0].attributes.push({
      attr_key: "notes", name: "notes", alias: "备注", name_zh: "备注", name_en: "notes",
      data_type: "varchar", enabled: true, required: false, description: "备注", governance_spec: {},
    });
    setDraft(42, secondDraft, "v3.4");
    const secondImpact = await publish.inspectImpact!.inspect(host, [{ target: null, input: { args: [42] } }]);
    const second = await publish.execute(host, null, { args: [42] }, "intent-ownership-second", secondImpact?.basis);
    expect(second.kind).toBe("success");
    persistAttempt("intent-ownership-second", secondImpact?.basis, second, [42]);

    governance.list = [...(governance.list as any[]), { id: 43, project_id: 7, version: "v3.2", status: "draft", namespace: "other_ontology" }];
    setDraft(43, documentDraft(), "v3.2");
    const unrelatedImpact = await publish.inspectImpact!.inspect(host, [{ target: null, input: { args: [43] } }]);
    const unrelated = await publish.execute(host, null, { args: [43] }, "intent-ownership-unrelated", unrelatedImpact?.basis);
    expect(unrelated.kind).toBe("success");
    persistAttempt("intent-ownership-unrelated", unrelatedImpact?.basis, unrelated, [43]);
    expect(state.objects.map(item => item.className)).toContain("DocConcept");

    const kept = await inspectPlatformOntologyPublish(host, 42);
    expect(kept.attribution).toMatchObject({ status: "verified", definitionKeyCount: 4 });
    expect(kept.diff.objects.unattributed.map(item => item.className)).toContain("DocConcept");
    expect(kept.diff.objects.removed).toEqual([]);
    expect(kept.diff.objects.modified).toEqual([]);
    expect(kept.diff.attributes.added).toEqual([]);
    expect(kept.diff.attributes.removed).toEqual([]);

    const tier = state.attributes.find(item => item.className === "Customer" && item.name === "tier")!;
    tier.description = "外部修改后的客户等级";
    const notes = state.attributes.find(item => item.className === "Customer" && item.name === "notes")!;
    state.attributes = state.attributes.filter(item => item !== notes);
    state.attributes.push({ ...notes, description: "外部删除后重建的备注" });
    const postsBeforeInspect = calls.filter(call => call.method === "POST").length;
    const drifted = await inspectPlatformOntologyPublish(host, 42);
    expect(calls.filter(call => call.method === "POST")).toHaveLength(postsBeforeInspect);
    expect(drifted.attribution.status).toBe("verified");
    expect(drifted.attribution.unverifiedMatched).toEqual(expect.arrayContaining([
      "attribute:Customer.tier", "attribute:Customer.notes",
    ]));
    expect(drifted.attribution.definitionKeyCount).toBe(2);
    expect(drifted.blockers.some(item => item.code === "PLATFORM_ONTOLOGY_TARGET_ATTRIBUTION_REQUIRED")).toBe(true);
    expect(drifted.publishPlan.mode).toBe("blocked");
    expect(state.attributes.find(item => item.name === "tier")?.description).toBe("外部修改后的客户等级");
    expect(state.attributes.find(item => item.name === "notes")?.description).toBe("外部删除后重建的备注");
  });

  it("attributes only the contiguous receipt-verified prefix when persisted provenance breaks", async () => {
    resetPublishHistory();
    const state = emptyPlatform();
    const { host } = fixtureHost(state);
    setDraft(42, multiObjectDocumentDraft(), "v4.0");
    const publish = operation("publishPlatformOntology");
    const impact = await publish.inspectImpact!.inspect(host, [{ target: null, input: { args: [42] } }]);
    const basis = impact?.basis as Record<string, any>;
    const receipt = await publish.execute(host, null, { args: [42] }, "intent-prefix-receipt", basis);
    expect(receipt.kind).toBe("success");
    const progress = structuredClone(platformPublishHistory.progressById.get("intent-prefix-receipt")) as Record<string, any>;
    progress.completed[1].verifiedBy = "readback";
    platformPublishHistory.progressById.set("intent-prefix-receipt", progress);
    persistAttempt("intent-prefix-receipt", basis, receipt, [42]);

    const readback = await inspectPlatformOntologyPublish(host, 42);
    expect(readback.attribution.status).toBe("verified");
    expect(readback.attribution.definitionKeyCount).toBe(2);
    expect(readback.attribution.unverifiedMatched).toEqual(expect.arrayContaining([
      "object:DocB", "attribute:DocA.title", "attribute:DocB.doc_b_id", "relationship:references",
    ]));
  });
  it("permits a single direct action only for a fresh server-inspected additive basis", async () => {
    const state = emptyPlatform();
    const { host } = fixtureHost(state);
    setDraft(42, multiObjectDocumentDraft(), "v4.0");
    const publish = operation("publishPlatformOntology");
    const preview = await inspectPlatformOntologyPublish(host, 42);
    const args = [42, { action: "start", expectedBasisDigest: preview.basis!.basisDigest }];
    const inspect = (input: unknown[]) => publish.inspectImpact!.inspect(host, [{ target: null, input: { args: input } }]);
    expect(await inspect(args)).toMatchObject({ directHumanAction: true, basis: preview.basis });
    expect(await inspect([42])).not.toHaveProperty("directHumanAction");
    await expect(inspect([42, { directHumanAction: true }])).rejects.toThrow();
    setDraft(42, documentDraft(), "v3.2");
    await expect(inspect(args)).rejects.toMatchObject({ code: "PLATFORM_ONTOLOGY_PUBLISH_BASIS_CHANGED" });
    expect(state.writeAttempts).toBe(0);
  });

  it("continues only a verified refusal on a new click, never a pending or unknown write", async () => {
    for (const makeBridge of [productionSyncPublishBridge, productionModelingPublishBridge]) {
      resetPublishHistory();
      const state = emptyPlatform("refuse-422");
      state.failOnWriteAttempt = 2;
      const { host } = fixtureHost(state);
      setDraft(42, multiObjectDocumentDraft(), "v4.0");
      const bridge = await makeBridge(host);
      await expect(publishPlatformOntologyThroughBridge(bridge, { ontologyId: 42 })).rejects.toMatchObject({ code: "PLATFORM_ONTOLOGY_WRITE_REFUSED" });
      expect(state.writeAttempts).toBe(2);
      state.failOnWriteAttempt = undefined;
      state.postBehavior = "apply";
      const result = await publishPlatformOntologyThroughBridge(bridge, { ontologyId: 42 });
      expect(result.status).toBe("executed");
      expect(state.writeAttempts).toBe(6);
      expect((await publishPlatformOntologyThroughBridge(bridge, { ontologyId: 42 })).status).toBe("noop");
      expect(state.writeAttempts).toBe(6);
    }
  });

  it("stops on an explicit safe failure and resumes only the failed and remaining steps", async () => {
    const state = emptyPlatform("refuse-422");
    state.failOnWriteAttempt = 2;
    const { host, calls } = fixtureHost(state);
    setDraft(42, multiObjectDocumentDraft(), "v4.0");
    const publish = operation("publishPlatformOntology");
    const impact = await publish.inspectImpact!.inspect(host, [{ target: null, input: { args: [42] } }]);
    const basis = impact?.basis as Record<string, any>;
    const planId = basis.publishPlan.hash;

    const failed = await publish.execute(host, null, { args: [42] }, "intent-explicit-fail-1", basis);
    expect(failed).toMatchObject({ kind: "refusal", code: "PLATFORM_ONTOLOGY_WRITE_REFUSED" });
    expect((failed as any).details.planState).toMatchObject({
      status: "failed", completedCount: 1, totalCount: 5, canResume: true,
    });
    const failedProgress = platformPublishHistory.progressById.get("intent-explicit-fail-1") as any;
    expect(failedProgress).toMatchObject({
      status: "failed", attempt: 0,
      currentStep: { index: 1, state: "failed", retryable: true },
    });
    expect(failedProgress.completed).toHaveLength(1);
    expect(failedProgress.currentStep.requestKey).toMatch(/^[a-f0-9]{64}$/);
    expect(state.writeAttempts).toBe(2);

    persistAttempt("intent-explicit-fail-1", basis, failed, [42]);
    state.failOnWriteAttempt = undefined;
    state.postBehavior = "apply";
    const resumePreview = await inspectPlatformOntologyPublish(host, 42, { action: "resume", planId });
    expect(resumePreview.activePublish).toMatchObject({ status: "failed", completedCount: 1, canResume: true });
    expect(resumePreview.publishPlan.mode).toBe("staged");
    const resumeImpact = await publish.inspectImpact!.inspect(host, [{
      target: null, input: { args: [42, { action: "resume", planId }] },
    }]);
    expect((resumeImpact?.basis as Record<string, any>).action).toBe("resume");

    const resumed = await publish.execute(host, null,
      { args: [42, { action: "resume", planId }] }, "intent-explicit-fail-2", resumeImpact?.basis);
    expect(resumed).toMatchObject({ kind: "success", data: { result: {
      status: "executed", planState: { status: "completed", completedCount: 5, totalCount: 5 },
    } } });
    expect(state.objects).toHaveLength(2);
    expect(state.attributes).toHaveLength(4);
    expect(state.relationships).toHaveLength(1);
    expect(state.writeAttempts).toBe(6);
    expect(calls.filter(call => call.method === "POST")).toHaveLength(6);
    // The verified first object step was skipped on resume and never sent twice.
    expect(calls.filter(call => call.method === "POST" && call.body?.primaryKeyName === "doc_a_id")).toHaveLength(1);
  });

  it("keeps a mid-plan timeout/5xx as unknown, blocks blind resume, and never attributes the unknown step from a matching readback", async () => {
    const state = emptyPlatform("apply-then-500");
    state.failOnWriteAttempt = 2;
    const { host, calls } = fixtureHost(state);
    setDraft(42, multiObjectDocumentDraft(), "v4.0");
    const publish = operation("publishPlatformOntology");
    const impact = await publish.inspectImpact!.inspect(host, [{ target: null, input: { args: [42] } }]);
    const basis = impact?.basis as Record<string, any>;
    const planId = basis.publishPlan.hash;
    const unknownStepId = basis.publishPlan.steps[1].id;

    const unknown = await publish.execute(host, null, { args: [42] }, "intent-unknown-step-1", basis);
    expect(unknown.kind).toBe("unknown");
    expect(unknown.message).toContain("不能认定是本次写入成功");
    const unknownProgress = platformPublishHistory.progressById.get("intent-unknown-step-1") as any;
    expect(unknownProgress).toMatchObject({ status: "unknown", currentStep: { index: 1, state: "unknown" } });
    expect(state.writeAttempts).toBe(2);
    expect(state.objects).toHaveLength(2);

    persistAttempt("intent-unknown-step-1", basis, unknown, [42]);
    const resumePreview = await inspectPlatformOntologyPublish(host, 42, { action: "resume", planId });
    expect(resumePreview.activePublish).toMatchObject({
      status: "unknown", completedCount: 1, totalCount: 5, canResume: false, canStop: true,
    });
    expect(resumePreview.activePublish?.unknownStepIds).toContain(unknownStepId);
    expect(resumePreview.activePublish?.pendingStepIds).toContain(unknownStepId);
    expect(resumePreview.activePublish?.resumeBlocker?.code).toBe("PLATFORM_ONTOLOGY_PUBLISH_UNKNOWN_STEP_UNRECONCILED");
    await expect(publish.inspectImpact!.inspect(host, [{
      target: null, input: { args: [42, { action: "resume", planId }] },
    }])).rejects.toMatchObject({ status: 409 });
    expect(state.writeAttempts).toBe(2);
    expect(calls.filter(call => call.method === "POST")).toHaveLength(2);

    const stopImpact = await publish.inspectImpact!.inspect(host, [{
      target: null, input: { args: [42, { action: "stop", planId }] },
    }]);
    const stopped = await publish.execute(host, null,
      { args: [42, { action: "stop", planId }] }, "intent-unknown-stop", stopImpact?.basis);
    expect(stopped).toMatchObject({ kind: "success", data: { result: {
      status: "stopped", planState: { status: "stopped", completedCount: 1, totalCount: 5 },
    } } });
    expect(state.writeAttempts).toBe(2);
    persistAttempt("intent-unknown-stop", stopImpact?.basis, stopped, [42]);

    const fresh = await inspectPlatformOntologyPublish(host, 42);
    expect(fresh.blockers.some(item => item.code === "PLATFORM_ONTOLOGY_PUBLISH_ACTIVE_PLAN")).toBe(false);
    expect(fresh.blockers.some(item => item.code === "PLATFORM_ONTOLOGY_TARGET_ATTRIBUTION_REQUIRED")).toBe(true);
    expect(fresh.attribution.unverifiedMatched).toContain("object:DocB");
    expect(state.writeAttempts).toBe(2);
  });

  it("blocks resume on plan drift instead of replaying any remaining step", async () => {
    const state = emptyPlatform("refuse-409");
    state.failOnWriteAttempt = 2;
    const { host, calls } = fixtureHost(state);
    setDraft(42, multiObjectDocumentDraft(), "v4.0");
    const publish = operation("publishPlatformOntology");
    const impact = await publish.inspectImpact!.inspect(host, [{ target: null, input: { args: [42] } }]);
    const basis = impact?.basis as Record<string, any>;
    const planId = basis.publishPlan.hash;
    const failed = await publish.execute(host, null, { args: [42] }, "intent-drift-1", basis);
    expect(failed).toMatchObject({ kind: "refusal", code: "PLATFORM_ONTOLOGY_WRITE_REFUSED" });
    persistAttempt("intent-drift-1", basis, failed, [42]);
    state.objects.push({ className: "UnexpectedExternalObject", showName: "外部对象", description: "计划外" });
    const before = state.writeAttempts;
    const drift = await inspectPlatformOntologyPublish(host, 42, { action: "resume", planId });
    expect(drift.activePublish).toMatchObject({ status: "drift", canResume: false });
    expect(drift.activePublish?.resumeBlocker?.code).toBe("PLATFORM_ONTOLOGY_PUBLISH_PLAN_DRIFT");
    expect(drift.blockers.length).toBeGreaterThan(0);
    await expect(publish.inspectImpact!.inspect(host, [{
      target: null, input: { args: [42, { action: "resume", planId }] },
    }])).rejects.toMatchObject({ status: 409 });
    expect(state.writeAttempts).toBe(before);
    expect(calls.filter(call => call.method === "POST")).toHaveLength(before);
  });

  it("stops a partial plan without platform writes, preserves completed scope, and lets a fresh preflight replace it", async () => {
    const state = emptyPlatform("refuse-422");
    state.failOnWriteAttempt = 2;
    const { host, calls } = fixtureHost(state);
    setDraft(42, multiObjectDocumentDraft(), "v4.0");
    const publish = operation("publishPlatformOntology");
    const impact = await publish.inspectImpact!.inspect(host, [{ target: null, input: { args: [42] } }]);
    const basis = impact?.basis as Record<string, any>;
    const planId = basis.publishPlan.hash;
    const failed = await publish.execute(host, null, { args: [42] }, "intent-stop-source", basis);
    expect(failed).toMatchObject({ kind: "refusal", code: "PLATFORM_ONTOLOGY_WRITE_REFUSED" });
    persistAttempt("intent-stop-source", basis, failed, [42]);
    const beforeStop = state.writeAttempts;
    const stopImpact = await publish.inspectImpact!.inspect(host, [{
      target: null, input: { args: [42, { action: "stop", planId }] },
    }]);
    const stopped = await publish.execute(host, null,
      { args: [42, { action: "stop", planId }] }, "intent-stop-current", stopImpact?.basis);
    expect(stopped).toMatchObject({ kind: "success", data: { result: {
      status: "stopped", applied: false,
      planState: { status: "stopped", completedCount: 1, totalCount: 5 },
      verification: { complete: false },
    } } });
    expect(state.writeAttempts).toBe(beforeStop);
    expect(calls.filter(call => call.method === "POST")).toHaveLength(beforeStop);
    persistAttempt("intent-stop-current", stopImpact?.basis, stopped, [42]);

    const fresh = await inspectPlatformOntologyPublish(host, 42);
    expect(fresh.blockers.some(item => item.code === "PLATFORM_ONTOLOGY_PUBLISH_ACTIVE_PLAN")).toBe(false);
    expect(fresh.publishPlan.mode).toBe("staged");
    expect(fresh.publishPlan.hash).not.toBe(planId);
  });

  it("stops a source- and platform-drifted plan through both production bridges without writing or promoting failure", async () => {
    const entries = [
      ["sync", productionSyncPublishBridge],
      ["modeling", productionModelingPublishBridge],
    ] as const;
    for (const [entry, makeBridge] of entries) {
      resetPublishHistory();
      const state = emptyPlatform("refuse-422");
      state.failOnWriteAttempt = 2;
      const { host, calls } = fixtureHost(state);
      setDraft(42, multiObjectDocumentDraft(), "v4.0");
      const bridge = await makeBridge(host);
      const failed = await publishPlatformOntologyThroughBridge(bridge, { ontologyId: 42 })
        .catch((error: unknown) => error) as Record<string, any>;
      expect(failed.code, entry).toBe("PLATFORM_ONTOLOGY_WRITE_REFUSED");
      const failedIntent = platformPublishHistory.rows.at(-1)!.intent as Record<string, any>;
      const planId = failedIntent.basis.publishPlan.hash as string;
      const secondStepId = failedIntent.basis.publishPlan.steps[1].id as string;
      expect(state.writeAttempts, entry).toBe(2);

      const changedDraft = multiObjectDocumentDraft();
      changedDraft.version = "v4.1";
      changedDraft.classes[0].description = "外部修改后的工作稿对象";
      setDraft(42, changedDraft, "v4.1");
      state.objects.push({ className: "UnexpectedExternalObject", showName: "外部对象", description: "计划外" });
      const writesBeforeStop = state.writeAttempts;
      const postsBeforeStop = calls.filter(call => call.method === "POST").length;

      const stopped = await publishPlatformOntologyThroughBridge(bridge, { ontologyId: 42, action: "stop", planId });
      expect(stopped, entry).toMatchObject({
        status: "stopped", blocked: false,
        result: {
          status: "stopped", applied: false,
          verification: { complete: false, platformReadback: false, sourceReadback: true },
          planState: {
            status: "stopped", completedCount: 1, totalCount: 5,
            failedStepId: secondStepId, unknownStepIds: [],
          },
          attribution: { attributable: false, definitionKeys: [] },
          message: expect.stringContaining("偏离旧计划基线"),
        },
      });
      expect(state.writeAttempts, entry).toBe(writesBeforeStop);
      expect(calls.filter(call => call.method === "POST"), entry).toHaveLength(postsBeforeStop);
      expect(state.objects.find(item => item.className === "UnexpectedExternalObject")?.description).toBe("计划外");
      const stoppedIntent = platformPublishHistory.rows.at(-1)!.intent as Record<string, any>;
      expect(stoppedIntent.gewuPublishProgress, entry).toMatchObject({
        action: "stop", status: "stopped", completed: [{ verifiedBy: "receipt" }],
        currentStep: { id: secondStepId, state: "failed" },
      });
    }
  });
  it("requires a separate destructive confirmation before executing update/delete steps", async () => {
    await seedOwnedObject(objectDraft("Customer", "客户", "客户对象", "v3.1"), "v3.1", "owned-destructive-customer");
    const state = customerPlatform();
    const { host, calls } = fixtureHost(state);
    setDraft(42, documentDraft(), "v3.2");
    const publish = operation("publishPlatformOntology");
    const impact = await publish.inspectImpact!.inspect(host, [{ target: null, input: { args: [42] } }]);
    const basis = impact?.basis as Record<string, any>;
    expect(basis.publishPlan.destructive).toBe(true);
    expect(basis.publishPlan.steps.map((step: any) => step.kind)).toEqual(["create_object", "delete_object"]);
    expect(impact?.option).toMatchObject({ checked: false });
    const bound = await publish.inspectImpact!.inspect(host, [{ target: null, input: {
      args: [42, { action: "start", expectedBasisDigest: basis.basisDigest }],
    } }]);
    expect(bound).not.toHaveProperty("directHumanAction");
    expect(bound?.option).toMatchObject({ checked: false });
    expect(state.writeAttempts).toBe(0);

    const refused = await publish.execute(host, null, { args: [42] }, "intent-destructive-no-option", basis);
    expect(refused).toMatchObject({ kind: "refusal", code: "PLATFORM_ONTOLOGY_DESTRUCTIVE_CONFIRMATION_REQUIRED" });
    expect(state.writeAttempts).toBe(0);

    const confirmed = await (publish.execute as any)(host, null, { args: [42] },
      "intent-destructive-confirmed", basis, true) as Record<string, unknown>;
    expect(confirmed).toMatchObject({ kind: "success", data: { result: {
      status: "executed", planState: { status: "completed", completedCount: 2, totalCount: 2 },
    } } });
    expect(state.objects.map(item => item.className)).toEqual(["DocConcept"]);
    expect(state.relationships).toEqual([]);
    expect(calls.filter(call => call.method === "POST").map(call => new URL(call.url, "http://localhost").pathname)).toEqual([
      "/api/data-query/ontology/model/object-type/create",
      "/api/data-query/ontology/model/object-type/delete",
    ]);
  });

  it("rejects execution or resume by a different trusted user or domain before any write", async () => {
    const state = emptyPlatform();
    const { host } = fixtureHost(state);
    setDraft(42, multiObjectDocumentDraft(), "v4.0");
    const publish = operation("publishPlatformOntology");
    const impact = await publish.inspectImpact!.inspect(host, [{ target: null, input: { args: [42] } }]);
    const foreign = {
      ...host,
      initiator: { owner: { domainId: "domain-foreign", userId: "user-foreign" }, credentials: {} },
      executor: { owner: { domainId: "domain-foreign", userId: "user-foreign" }, credentials: {} },
    } as unknown as PanelOperationHost;
    const result = await publish.execute(foreign, null, { args: [42] }, "intent-foreign-owner", impact?.basis);
    expect(result).toMatchObject({ kind: "refusal", code: "PLATFORM_ONTOLOGY_PUBLISH_PLAN_FORBIDDEN" });
    expect(state.writeAttempts).toBe(0);
  });

  it("continues a real staged plan through both production bridges after an explicit 422 and skips the receipt-verified first step", async () => {
    const entries = [
      ["sync", productionSyncPublishBridge],
      ["modeling", productionModelingPublishBridge],
    ] as const;
    for (const [entry, makeBridge] of entries) {
      resetPublishHistory();
      const state = emptyPlatform("refuse-422");
      state.failOnWriteAttempt = 2;
      const { host, calls } = fixtureHost(state);
      setDraft(42, multiObjectDocumentDraft(), "v4.0");
      const bridge = await makeBridge(host);
      const failed = await publishPlatformOntologyThroughBridge(bridge, { ontologyId: 42 }).catch((error: unknown) => error) as Record<string, any>;
      expect(failed.code, entry).toBe("PLATFORM_ONTOLOGY_WRITE_REFUSED");
      expect(state.writeAttempts, entry).toBe(2);
      const failedRow = platformPublishHistory.rows.at(-1)!;
      const failedIntent = failedRow.intent as Record<string, any>;
      const planId = failedIntent.basis.publishPlan.hash as string;
      expect(failedIntent.gewuPublishProgress, entry).toMatchObject({
        status: "failed", completed: [{ verifiedBy: "receipt" }],
        currentStep: { index: 1, state: "failed", retryable: true },
      });
      state.failOnWriteAttempt = undefined;
      state.postBehavior = "apply";

      const resumed = await publishPlatformOntologyThroughBridge(bridge, { ontologyId: 42, action: "resume", planId });
      expect(resumed, entry).toMatchObject({
        status: "executed", blocked: false,
        result: {
          status: "executed",
          verification: { complete: true, platformReadback: true, sourceReadback: true },
          planState: { status: "completed", completedCount: 5, totalCount: 5 },
        },
      });
      expect(state.writeAttempts, entry).toBe(6);
      expect(state.objects, entry).toHaveLength(2);
      expect(state.attributes, entry).toHaveLength(4);
      expect(state.relationships, entry).toHaveLength(1);
      const posts = calls.filter(call => call.method === "POST");
      expect(posts, entry).toHaveLength(6);
      expect(posts.filter(call => call.body?.primaryKeyName === "doc_a_id"), entry).toHaveLength(1);
    }
  });

  it("records stop without executing or attributing a single-step unknown result through both production bridges", async () => {
    const entries = [
      ["sync", productionSyncPublishBridge],
      ["modeling", productionModelingPublishBridge],
    ] as const;
    for (const [entry, makeBridge] of entries) {
      resetPublishHistory();
      const state = emptyPlatform("apply-empty-201");
      const { host, calls } = fixtureHost(state);
      setDraft(42, documentDraft(), "v3.2");
      const bridge = await makeBridge(host);
      const unknown = await publishPlatformOntologyThroughBridge(bridge, { ontologyId: 42 }).catch((error: unknown) => error) as Record<string, any>;
      expect(unknown.outcomeKind, entry).toBe("unknown");
      expect(state.writeAttempts, entry).toBe(1);
      const unknownRow = platformPublishHistory.rows.at(-1)!;
      const unknownIntent = unknownRow.intent as Record<string, any>;
      const planId = unknownIntent.basis.publishPlan.hash as string;
      const stepId = unknownIntent.basis.publishPlan.steps[0].id as string;
      expect(unknownIntent.gewuPublishProgress, entry).toMatchObject({
        status: "unknown", completed: [], currentStep: { id: stepId, state: "unknown" },
      });

      const stopped = await publishPlatformOntologyThroughBridge(bridge, { ontologyId: 42, action: "stop", planId });
      expect(stopped, entry).toMatchObject({
        status: "stopped", blocked: false,
        result: {
          status: "stopped", applied: false,
          verification: { complete: false, platformReadback: false },
          planState: {
            status: "stopped", completedCount: 0, totalCount: 1,
            unknownStepIds: [stepId],
          },
          attribution: { attributable: false, definitionKeys: [] },
        },
      });
      expect(state.writeAttempts, entry).toBe(1);
      expect(calls.filter(call => call.method === "POST"), entry).toHaveLength(1);
    }
  });

  it("does not turn a multi-step last-step 500 or empty 201 into success when stopping", async () => {
    for (const behavior of ["apply-then-500", "apply-empty-201"] as const) {
      resetPublishHistory();
      const state = emptyPlatform(behavior);
      state.failOnWriteAttempt = 5;
      const { host, calls } = fixtureHost(state);
      setDraft(42, multiObjectDocumentDraft(), "v4.0");
      const bridge = await productionSyncPublishBridge(host);
      const unknown = await publishPlatformOntologyThroughBridge(bridge, { ontologyId: 42 }).catch((error: unknown) => error) as Record<string, any>;
      expect(unknown.outcomeKind, behavior).toBe("unknown");
      expect(state.writeAttempts, behavior).toBe(5);
      expect(state.objects, behavior).toHaveLength(2);
      expect(state.relationships, behavior).toHaveLength(1);
      const row = platformPublishHistory.rows.at(-1)!;
      const intent = row.intent as Record<string, any>;
      const planId = intent.basis.publishPlan.hash as string;
      const unknownStepId = intent.basis.publishPlan.steps[4].id as string;
      expect(intent.gewuPublishProgress, behavior).toMatchObject({
        status: "unknown", currentStep: { index: 4, state: "unknown" },
      });
      expect(intent.gewuPublishProgress.completed, behavior).toHaveLength(4);

      const stopped = await publishPlatformOntologyThroughBridge(bridge, { ontologyId: 42, action: "stop", planId });
      expect(stopped, behavior).toMatchObject({
        status: "stopped",
        result: {
          status: "stopped", applied: false,
          verification: { complete: false },
          planState: {
            status: "stopped", completedCount: 4, totalCount: 5,
            unknownStepIds: [unknownStepId],
          },
          attribution: { attributable: false, definitionKeys: [] },
        },
      });
      expect(state.writeAttempts, behavior).toBe(5);
      expect(calls.filter(call => call.method === "POST"), behavior).toHaveLength(5);
    }
  });

  it("stops a late-applied timeout or a concurrently matched last definition without claiming the unknown step", async () => {
    resetPublishHistory();
    const timed = emptyPlatform("apply");
    const baseTimed = fixtureHost(timed);
    let primaryPosts = 0;
    const timedHost = {
      ...baseTimed.host,
      async request(url: string, init?: RequestInit) {
        const response = await baseTimed.host.request(url, init ?? {});
        if (init?.method === "POST") {
          primaryPosts += 1;
          if (timed.writeAttempts === 5) throw new TypeError("timeout after platform apply");
        }
        return response;
      },
    } as unknown as PanelOperationHost;
    setDraft(42, multiObjectDocumentDraft(), "v4.0");
    const timedBridge = await productionModelingPublishBridge(timedHost);
    const timedUnknown = await publishPlatformOntologyThroughBridge(timedBridge, { ontologyId: 42 }).catch((error: unknown) => error) as Record<string, any>;
    expect(timedUnknown.outcomeKind).toBe("unknown");
    expect(primaryPosts).toBe(5);
    expect(timed.relationships).toHaveLength(1);
    const timedIntent = platformPublishHistory.rows.at(-1)!.intent as Record<string, any>;
    const timedPlanId = timedIntent.basis.publishPlan.hash as string;
    const lastStep = timedIntent.basis.publishPlan.steps[4];
    const timedStopped = await publishPlatformOntologyThroughBridge(timedBridge, { ontologyId: 42, action: "stop", planId: timedPlanId });
    expect(timedStopped).toMatchObject({
      status: "stopped",
      result: {
        status: "stopped", applied: false,
        planState: { status: "stopped", completedCount: 4, totalCount: 5, unknownStepIds: [lastStep.id] },
        attribution: { attributable: false, definitionKeys: [] },
      },
    });
    expect(primaryPosts).toBe(5);
    expect(timed.writeAttempts).toBe(5);

    resetPublishHistory();
    const concurrentState = emptyPlatform("apply");
    const primary = fixtureHost(concurrentState);
    const concurrentHost = {
      ...primary.host,
      async request(url: string, init?: RequestInit) {
        if (init?.method === "POST" && concurrentState.writeAttempts === 4) {
          throw new TypeError("timeout before this request reached the platform");
        }
        return primary.host.request(url, init ?? {});
      },
    } as unknown as PanelOperationHost;
    setDraft(42, multiObjectDocumentDraft(), "v4.0");
    const concurrentBridge = await productionSyncPublishBridge(concurrentHost);
    const concurrentUnknown = await publishPlatformOntologyThroughBridge(concurrentBridge, { ontologyId: 42 }).catch((error: unknown) => error) as Record<string, any>;
    expect(concurrentUnknown.outcomeKind).toBe("unknown");
    expect(concurrentState.writeAttempts).toBe(4);
    expect(primary.calls.filter(call => call.method === "POST")).toHaveLength(4);
    const concurrentIntent = platformPublishHistory.rows.at(-1)!.intent as Record<string, any>;
    const concurrentPlan = concurrentIntent.basis.publishPlan as Record<string, any>;
    const concurrentPlanId = concurrentPlan.hash as string;
    const finalStep = concurrentPlan.steps[4] as Record<string, any>;

    const otherWriter = fixtureHost(concurrentState);
    const concurrentResponse = await otherWriter.host.request(`/api/data-query${finalStep.path}`, {
      method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(finalStep.body),
    });
    expect(concurrentResponse.status).toBe(201);
    expect(concurrentState.writeAttempts).toBe(5);
    expect(concurrentState.relationships).toHaveLength(1);
    const stopped = await publishPlatformOntologyThroughBridge(concurrentBridge, {
      ontologyId: 42, action: "stop", planId: concurrentPlanId,
    });
    expect(stopped).toMatchObject({
      status: "stopped",
      result: {
        status: "stopped", applied: false,
        verification: { complete: false },
        planState: {
          status: "stopped", completedCount: 4, totalCount: 5,
          unknownStepIds: [finalStep.id],
        },
        attribution: { attributable: false, definitionKeys: [] },
      },
    });
    expect(primary.calls.filter(call => call.method === "POST")).toHaveLength(4);
    const readback = await inspectPlatformOntologyPublish(primary.host, 42);
    expect(readback.attribution.definitionKeyCount).toBe(6);
    expect(readback.attribution.unverifiedMatched).toContain("relationship:references");
  });

  it("maps platform read and write permission refusals without retrying the forbidden write", async () => {
    const deniedReadState = emptyPlatform();
    deniedReadState.forbidGetPath = "/ontology/model/object-types";
    const deniedReadHost = fixtureHost(deniedReadState);
    await expect(inspectPlatformOntologyPublish(deniedReadHost.host, 42)).rejects.toMatchObject({
      status: 403, code: "PLATFORM_ONTOLOGY_PUBLISH_FORBIDDEN",
    });
    expect(deniedReadHost.calls.every(call => call.method === "GET")).toBe(true);

    const deniedWriteState = emptyPlatform("forbidden-403");
    const deniedWriteHost = fixtureHost(deniedWriteState);
    const deniedWrite = await confirmAndExecute(deniedWriteHost.host, 42, "intent-forbidden");
    expect(deniedWrite).toMatchObject({ kind: "refusal", code: "PLATFORM_ONTOLOGY_WRITE_REFUSED" });
    expect(deniedWriteState.writeAttempts).toBe(1);
    expect(deniedWriteHost.calls.filter(call => call.method === "POST")).toHaveLength(1);
    expect(deniedWriteHost.calls.at(-1)?.method).toBe("GET");
  });
});
